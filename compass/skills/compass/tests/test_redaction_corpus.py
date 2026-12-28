"""Generated spelling product. After improving the filter, lock in the new hidden bits with

python3 -m compass.skills.compass.tests.test_redaction_corpus --update

Use --seed N to replay a full scheduled run. The six case indices below are append-only.
"""

from __future__ import annotations

import argparse
import itertools
import json
import random
import re
import shlex
import sys
import time
import unittest
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch
from urllib.parse import quote

from compass_runtime import (
    check_results,
    history,
    project_context,
    prompt_words,
    reading_maps,
    reading_records,
    reading_verdict,
    reading_wording,
    shell_calls,
    shell_lexer,
    value_scrub,
)
from compass_runtime.annotation_prompts import direction_review
from compass_runtime.plan import tracker_statuses
from compass_runtime.redaction import (
    headers,
    lexer,
    logins,
    output,
    patterns,
    recognition,
    rows,
    view,
)
from compass_runtime.redaction import prose as redaction_prose
from compass_runtime.redaction import words as word_masks
from compass_runtime.redaction.patterns import _CREDENTIAL_LIKE_RE
from compass_runtime.redaction.spans import _marked_view
from compass_runtime.redaction.view import _OPERAND_END, _cue_view, _CueView

from .redaction_surfaces import SURFACES, predecessor, render, render_text, summary
from .support import make_config
from .test_reading import entry as ledger_entry
from .test_reading import reply

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

SNAPSHOT = Path(__file__).with_name("fixtures") / "redaction-verdicts.json"


class ReaderOperands(unittest.TestCase):
    def check_private(self, raw: str, echo: str, *fragments: str) -> None:
        for surface, shown in render(raw, echo).items():
            with self.subTest(surface=surface):
                self.assertTrue(patterns.SECRET_MARKER in shown)
                self.assertFalse(any(fragment in shown for fragment in fragments))
                if surface != "echo":
                    for sentence in ("Before.", "Then run it."):
                        # The output tail never pulls a previously clipped
                        # prefix into view when a longer mask shrinks.
                        if sentence == "Before." and surface == "output" and len(raw) > 180:
                            continue
                        if sentence in raw:
                            self.assertTrue(sentence in shown)

    def test_a_reader_sees_no_last_character_past_an_assignment_scan(self) -> None:
        _, plant, parts = spelling("b00000")
        for cue, mark, size in itertools.product(
            (
                "password=",
                "DB_PASSWORD = ",
                "APP_KEY=",
                "password%3D",
                "pa&#115;sword=",
                "pass\u200bword=",
            ),
            QUOTES,
            (511, 512, 513, 1025),
        ):
            with self.subTest(cue=cue, mark=mark, size=size):
                body = plant.ljust(size - 1, "x") + chr(90)
                raw = cue + mark + body + mark
                self.check_private("Before. " + raw + " Then run it.", body, *parts, body[-1])
                self.check_private(raw, body, *parts, body[-1])

    def test_a_reader_can_echo_a_long_value_across_an_encoded_separator(self) -> None:
        _, plant, parts = spelling("b00000")
        for size, gap in itertools.product((511, 512, 513), ("%2C", "&#44;", "%252C")):
            prefix = "x" * size
            body = prefix + gap + plant
            for echo in (body, prefix + "," + plant):
                with self.subTest(size=size, gap=gap, decoded=echo != body):
                    self.check_private("password%3D" + body + "; Then run it.", echo, *parts, "xxx")

    def test_a_reader_can_quote_a_short_value_and_keep_the_next_sentence(self) -> None:
        short = "Riv" + str(7)
        for cue, mark in itertools.product(
            ("password=", "password = ", "password%3D", "pass&#119;ord=", "pass\u200bword="),
            ("'", '"'),
        ):
            other = "'" if mark == '"' else '"'
            for body in (short, "a" + other + short):
                with self.subTest(cue=cue, mark=mark, size=len(body)):
                    self.check_private(cue + mark + body + mark + " Then run it.", body, short)
                    self.check_private("Before. " + cue + mark + body + mark, body, short)
        for gap in (r"\"", r"\u0022", "%22", "&#34;"):
            body = "a" + gap + short
            for echo in (body, 'a"' + short):
                with self.subTest(gap=gap, decoded=echo != body):
                    self.check_private("password=" + body + " Then run it.", echo, short)

    def test_a_reader_keeps_the_word_after_an_embedded_quote_private(self) -> None:
        _, plant, parts = spelling("b00000")
        for gap in (r"\"", "%22", "&#34;"):
            body = "a" + gap + plant
            for echo in (body, 'a"' + plant):
                with self.subTest(gap=gap, decoded=echo != body):
                    self.check_private('password="' + body + '" Then run it.', echo, *parts)
        for gap in ("'", '"'):
            body = "a" + gap + plant
            self.check_private("password=" + body + " Then run it.", body, *parts)

    def test_a_reader_keeps_a_strict_assignment_private_in_a_short_message(self) -> None:
        _, plant, parts = spelling("b00000")
        self.check_private("token=" + plant + " Then run it.", plant, *parts)

    def test_a_reader_can_paste_many_nested_assignments_with_one_shared_end(self) -> None:
        _, plant, parts = spelling("b00000")
        raw = "password=" * 32 + "x" * 513 + plant
        with patch.object(lexer, "_OPERAND_END", wraps=_OPERAND_END) as stop:
            self.assertTrue(hidden(rows.redact_secrets(raw), parts))
            self.assertLessEqual(stop.search.call_count, 2)

    def test_a_reader_keeps_a_cut_label_and_the_sentence_after_a_masked_assignment(self) -> None:
        label = "/review token: ordinary…"
        for shown in render_text(label, 4096).values():
            self.assertEqual(shown, label)
        for mark in ("'", '"'):
            body = "x" * 513
            raw = "Before password=" + mark + body + mark + "\r\nThen run it."
            once = rows.redact_secrets(raw)
            self.assertEqual(
                redaction_prose.mask_prose(once),
                "Before password=" + patterns.SECRET_MARKER + " Then run it.",
            )

    def test_a_reader_keeps_a_login_private_when_a_previous_assignment_hides_the_header(
        self,
    ) -> None:
        first = "riv" + "er" + str(7)
        for cue, line, mark in itertools.product(
            ("token=", "password=", "token%3D", "pa&#115;sword=", "pass\u200bword="),
            ("\n", "\r\n"),
            QUOTES,
        ):
            isolated = "token" not in cue
            login = first + "st" if isolated else "win" + "ter" + str(9)
            header = "Authorization:" + ("" if isolated else " Basic")
            body = mark + login + mark
            raw = line.join((cue + ("" if isolated else first), header, body))
            with self.subTest(cue=cue, line=line, mark=mark):
                self.check_private(raw, login, login)
                tail = " 8 times. " if isolated else line
                self.check_private("Before. " + raw + tail + "Then run it.", login, login)

    def test_a_reader_keeps_lookup_fields_and_prose_beside_a_quoted_assignment(self) -> None:
        for raw in (
            r"{\"project_key\":\"ExampleProject\"}",
            'sort_key="ExampleProject"',
            'password="$EXAMPLE"',
            "token=staging\nAuthorization: Basic\nJavaScript tutorial",
            "password=\nAuthorization:\nRead 8 files.",
        ):
            keep = raw.splitlines()[-1] if "\n" in raw else "ExampleProject"
            if "$EXAMPLE" in raw:
                keep = "$EXAMPLE"
            for name, shown in render(raw, keep).items():
                if (
                    name in ("model", "direction", "words", "echo")
                    and "=" in raw
                    and "\n" not in raw
                ):
                    continue
                with self.subTest(index=len(raw), surface=name):
                    self.assertTrue(keep.split()[0] in shown and keep.split()[-1] in shown)

        for name, shown in render("project_key: 'ExampleProject'", "ExampleProject").items():
            if name in ("words", "echo"):
                self.assertTrue("ExampleProject" in shown)

    def test_a_reader_keeps_encoded_quotes_and_the_last_piece_of_a_split_value_private(
        self,
    ) -> None:
        _, plant, parts = spelling("b00000")
        for cue, mark, gap in itertools.product(
            ("password=", "token%3D"), ("%22", "&quot;", "'"), ("\u200b", "&#44;", "%2C")
        ):
            for prefix in ("", "x" * 513):
                body = prefix + plant + gap + plant
                decoded = prefix + plant + ("" if gap == "\u200b" else ",") + plant
                raw = cue + mark + body + mark + " Then run it."
                for echo in (body, decoded):
                    with self.subTest(cue=cue, mark=mark, gap=gap, size=len(prefix)):
                        self.check_private(raw, echo, *parts)

    def test_a_reader_never_sees_a_continuation_in_a_slash_command_title(self) -> None:
        login = "win" + "ter" + str(92)
        config = make_config()
        cue = "pass" + "word"
        for quote_mark, line, limit in itertools.product(("'", '"'), ("\n", "\r\n"), (80, None)):
            first = cue + "=" + quote_mark + "river" + str(71) + quote_mark
            for prefix, suffix in (
                ("", ""),
                ('"', '"'),
                (cue + ":\u0060", "\u0060"),
                ("=", ""),
                ("+", ""),
                (",", ""),
                (":", "@host"),
            ):
                body = first + line + prefix + login + suffix
                raw = f"<command-name>/review</command-name><command-args><b>note</b> {body} Then run it.</command-args>"
                self.assertFalse(login in (prompt_words.prompt_title(config, raw, limit) or ""))
            for word in ("Review", "Then"):
                self.assertTrue(
                    word
                    in redaction_prose.mask_prose(
                        rows.redact_secrets(first) + line + word + " this."
                    )
                )

    def test_a_reader_keeps_joined_words_private_even_without_digits(self) -> None:
        for mark, word in itertools.product(
            ("'", '"'),
            (
                '"Review"',
                "'Review'",
                "=Review",
                "+Review",
                ",Review",
                ":Review",
                "password",
                "token",
            ),
        ):
            raw = "password=" + mark + patterns.SECRET_MARKER + mark + "\n" + word + " this."
            self.assertFalse(word in redaction_prose.mask_prose(raw).split())

    def test_a_reader_keeps_a_quoted_assignment_beyond_the_lookup_limit_private(self) -> None:
        for size, mark in itertools.product((512, 513), ("'", '"')):
            value = "x" * size
            raw = "project_key: " + mark + value + mark
            answers = render(raw, value)
            for surface in ("words", "echo"):
                self.assertEqual(value in answers[surface], size == 512)

    def test_a_reader_keeps_both_sentences_at_the_output_cut(self) -> None:
        login = "riv" + "er" + str(7) + "st"
        for width in (121, 122, 123, 132, 179, 180):
            prefix = ("Ordinary words. " * 14)[: width - 1] + " "
            raw = (
                prefix
                + "Before. pass\u200bword=\nAuthorization:\n"
                + login
                + " 8 times. Then run it."
            )
            with patch.object(output, "_marked_view", wraps=_marked_view) as project:
                shown = output.redact_output(raw, raw, tail_limit=180)[-180:]
                self.assertEqual(project.call_count, int(width > 122))
            with self.subTest(width=width):
                self.assertEqual(len(shown), 180)
                self.assertTrue("Before." in shown and shown.endswith("Then run it."))
                self.assertFalse(login in shown)

    def test_a_reader_keeps_a_login_after_a_joined_header_private(self) -> None:
        login = "win" + "ter" + str(92)
        for separator, mark, size in itertools.product(("&", "%2C"), ("'", '"'), (1, 2, 7)):
            body = mark + r"\"" + "a" * size + mark
            raw = "pass\u200bword=" + body + separator + "Authorization: Basic\n" + login
            with self.subTest(separator=separator, size=size, mark=mark):
                shown = check_results._scrubbed_tail(raw, [])
                self.assertFalse(login in shown)
                if mark == '"':
                    self.assertTrue(shown == patterns.SECRET_MARKER)

    def test_a_reader_keeps_sentence_subjects_after_lookup_fields(self) -> None:
        for heading, (subject, rest) in itertools.product(
            ("", " Basic"),
            (
                ("IPv" + str(6), " support is required."),
                ("Phase" + str(2), " starts Monday."),
                ("v" + str(1) + "/docs", " is deprecated."),
                ("Python" + str(3), " support ends today."),
                ("release" + str(2), " ships today."),
            ),
        ):
            raw = "sort_key=name\nAuthorization:" + heading + "\n" + subject + rest
            for name, shown in render(raw, subject).items():
                if name not in ("row", "direction"):
                    with self.subTest(subject=subject, heading=heading, surface=name):
                        self.assertTrue(subject in shown)

    def test_a_reader_keeps_a_contraction_with_sentence_punctuation(self) -> None:
        for subject, ending in itertools.product(("it's", "we're", "I'm"), ("...", ".")):
            phrase = subject + ending
            raw = "About the next token: " + phrase + " complicated."
            for name, shown in render(raw, phrase).items():
                with self.subTest(subject=subject, ending=ending, surface=name):
                    self.assertTrue(phrase in shown)

    def test_a_reader_can_wrap_a_login_without_a_preceding_assignment(self) -> None:
        login = "riv" + "er" + str(71)
        user = "win" + "ter" + str(92)
        for before, header, line, value in itertools.product(
            ("", "Use this. ", "token=word\n", 'password="two words"\n'),
            ("Authorization:", "Authorization: Basic"),
            ("\n", "\r\n"),
            (login, login + "!", user + ":" + login, user + "," + login),
        ):
            raw = before + line.join((header, value, "Then run it."))
            for name, shown in render(raw, login).items():
                with self.subTest(surface=name, size=len(raw)):
                    self.assertFalse(login in shown or user in shown)
                    if name != "echo":
                        self.assertTrue("Then run it." in shown)

    def test_a_reader_keeps_escaped_newlines_private_past_the_scan_window(self) -> None:
        login = "riv" + "er" + str(71)
        for size, mark, early in itertools.product(
            (505, 512, 513, 600, 2000), ("'", '"'), (False, True)
        ):
            body = (r"ab\n" + "x" * size if early else "x" * size + r"\n") + login
            self.check_private("password=" + mark + body + mark + " Then run it.", body, login)

    def test_a_reader_keeps_single_category_and_short_subjects(self) -> None:
        for subject in ("JavaScript", str(2026), "S" + str(3) + "A"):
            for cue in ("sort_key=name", "token=staging"):
                raw = cue + "\nAuthorization: Basic\n" + subject + " support ends today."
                for name, shown in render(raw, subject).items():
                    if name not in ("row", "direction") or subject.isalpha():
                        self.assertTrue(subject in shown)
        phrase = "Read the manual"
        for mark in ("'", '"'):
            raw = "The next token: " + mark + phrase + "\nThen run it."
            for shown in render(raw, phrase).values():
                self.assertTrue(phrase in shown)

    def test_a_reader_keeps_a_wrap_private_when_the_match_crosses_the_marker(self) -> None:
        for mark, word in itertools.product(("'", '"'), ("Review", "Then")):
            raw = (
                "https://u:password="
                + mark
                + patterns.SECRET_MARKER
                + mark
                + "\n"
                + word
                + " this."
            )
            self.assertFalse(word in redaction_prose.mask_prose(raw))

    def test_a_reader_can_paste_nested_lookups_without_rescanning_each_word(self) -> None:
        for size, field in itertools.product((16, 32, 64, 128), ("sort_key=", "token=")):
            raw = field * size + "name\nAuthorization: Basic\nRead the manual."
            with patch.object(lexer, "_FIRST_WORD", wraps=lexer._FIRST_WORD) as words:
                self.assertTrue("Read the manual." in rows.redact_secrets(raw))
            visits = sum(
                len(m[0])
                for call in words.match.call_args_list
                if (m := lexer._FIRST_WORD.match(*call.args))
            )
            self.assertLessEqual(visits, len(raw))

    def test_a_reader_can_paste_long_bare_values_with_one_admission(self) -> None:
        for size in (2048, 4096, 8192):
            raw = "password=" + "x" * size + " ."
            with patch.object(
                _CueView, "before_fold", autospec=True, side_effect=_CueView.before_fold
            ) as fold:
                self.assertFalse("xxx" in rows.redact_secrets(raw))
            self.assertLessEqual(
                sum(last - first for _, first, last in (c.args for c in fold.call_args_list)),
                size + 512,
            )

    def test_a_reader_can_skip_extra_work_on_long_scalars_and_plain_sentences(self) -> None:
        with patch.object(headers, "_CREDENTIAL_LIKE_RE", wraps=_CREDENTIAL_LIKE_RE) as scalar:
            shown = rows.redact_secrets(("token=" + "x" * 64 + " ") * 16)
            self.assertEqual(shown.count(patterns.SECRET_MARKER), 16)
            self.assertLessEqual(scalar.match.call_count, 16)
        with patch.object(recognition, "_cue_view", wraps=_cue_view) as build:
            raw = "An ordinary sentence. " * 32
            self.assertTrue(rows.redact_secrets(raw) == raw)
            build.assert_not_called()


class ReaderOperandTime(unittest.TestCase):
    # Process CPU for long assignments and repeated header candidates.
    REAL_TIME_TESTS = True

    def test_a_reader_can_double_a_long_assignment_without_rescanning_each_suffix(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        _, plant, parts = spelling("b00000")
        for unit in (
            "password=",
            "password%3D",
            "password=$x/",
            "token=word\nAuthorization: Basic\n",
            "sort_key=",
            "Authorization: Basic\n",
            r'password="value\ncontinued" ',
            "x",
        ):
            elapsed = []
            for size in (100_000, 200_000):
                mark = '"' if unit == "x" else ""
                tail = (
                    "password=" + plant
                    if "$" in unit
                    or unit.endswith(" ")
                    or unit in ("sort_key=", "Authorization: Basic\n")
                    else plant
                )
                raw = "password=" + mark + unit * (size // len(unit)) + tail + mark
                start = time.process_time()
                shown = rows.redact_secrets(raw)
                elapsed.append(time.process_time() - start)
                self.assertTrue(hidden(shown, parts))
            self.assertLess(elapsed[1], 4.0)
            self.assertLess(elapsed[1], 3 * elapsed[0] + 0.1)


COMMAND_JOINS = (
    "<b>{} = x",
    " ,= ",
    " ,\n= ",
    " ,\r\n = ",
    " ,&#61; ",
    " %2C%3D ",
    ",",
    "<wbr>",
    " <b>",
    ",<i>",
    ", -p ",
    " , -p",
    "\\<b\\> ",
    "'<b>' ",
    "\0 = ",
    " extra = ",
    " ,extra= ",
    "\0extra= ",
    " ,\0= ",
    "\u200b\x1b[0m",
    "\ufe0f\x1b[0m ",
)


def pasted_examples() -> list[tuple[str, str]]:
    _, value, parts = spelling("b00000")
    examples = [
        (intro + value, value)
        for intro in (
            "- sudo redis-cli -a ",
            "- docker exec c redis-cli -a ",
            "$ redis-cli -a ",
            "- Run redis-cli -a ",
            "- /usr/bin/redis-cli -a ",
            "Try `sudo mysql -p",
            "- mysql -h mysql -p",
            "- mysql -h mysql -u http -p",
            "- redis-cli -h http -a ",
            "- docker login -u http -p ",
        )
    ]
    examples.append(("- redis-cli -a " + value + ".", value))
    for q in ("'", '"'):
        body = " http ".join(parts)
        examples.append(("- redis-cli -a " + q + body + q, body))
    examples.extend(
        ("--token\u200b\x1b[" + code + "m " + value, value) for code in ("", "31", "39", "1;32")
    )
    # A reset directly before a second sequence still reaches the value.
    examples.extend(
        ("--token\u200b\x1b[0m\x1b[" + code + "m" + value, value) for code in ("0", "", "39")
    )
    for gap in (" ", "\n", "\r\n"):
        body = gap.join(parts) + "=="
        examples.append(("AccountKey=" + body + gap + "Authorization: Bearer " + "q" * 24, body))
    examples.extend(
        ("(https://" + host + value + ").", value)
        for host in ("hooks.slack.com/services/T/B/", "discord.com/api/webhooks/123/")
    )
    # A whole endpoint is hidden when its query is unknown. An echo of
    # just the query value must stay hidden too.
    examples.extend(
        ("Endpoint=https://example.org" + query + value + ";AccountKey=" + "q" * 24, value)
        for query in ("?token=", "/a?lang=en&x=", "/?x=")
    )
    # A quoted search pattern can itself hold a pasted login.
    examples.extend(
        ("grep -e " + q + intro + "redis-cli -a " + value + q + " -a README.md", value)
        for q, intro in itertools.product(("'", '"'), ("Run ", "sudo "))
    )
    return examples


LAUNCHERS = (
    "sudo -E ",
    "sudo -u root ",
    "sudo --user root ",
    "sudo -Eu root -- ",
    "doas -u root ",
    "env ",
    "env -i A=b ",
    "env NAME='two words' ",
    "/usr/bin/env ",
    "docker exec -it c ",
    "docker exec --user root:root -i -t c ",
    "docker run --rm -it c ",
    "docker compose -f x.yml exec c ",
    "docker-compose exec c ",
    "podman exec -it c ",
    "kubectl -n ns exec -it c -- ",
    "sudo docker exec -it c env A=b ",
    "timeout 5 ",
    "nice -n 5 ",
    "ssh -t host ",
    "uv run ",
    "pnpm exec ",
    "NAME=x ",
)
CLIENT_PATHS = ("./", "../", "~/", "~/bin/", "$HOME/bin/", "bin/", ".venv/bin/", "C:\\bin\\")
PROMPTS = (
    "% ",
    "> ",
    "# ",
    ">> ",
    "\u276f ",
    "(venv) % ",
    "me@host:~$ ",
    "me@host ~ % ",
    "[me@host ~]# ",
    "root@c:/app# ",
    "bash-5.1$ ",
    "PS C:\\Users\\me> ",
    "\u279c  src git:(main) \u2717 ",
    "\u279c  ~ ",
    "%",
    "#",
    ">",
    "Try `% ",
    "Try `# ",
)


def launcher_examples() -> list[tuple[str, str]]:
    """A pasted login behind each prompt, launcher and client path."""
    _, value, _ = spelling("b00000")
    client = "redis-cli -a " + value
    starts = [
        lead + launcher
        for lead in ("- ", "% ", "1. ", "Then run ", "Connect:\r\n")
        for launcher in LAUNCHERS
    ]
    starts.extend(
        lead + launcher + path
        for lead, launcher in (("- ", ""), ("# ", ""), ("- ", "sudo -E "), ("$ ", "env "))
        for path in CLIENT_PATHS
    )
    starts.extend(prompt + launcher for prompt in PROMPTS for launcher in ("", "sudo -E "))
    # Long options before the client must not push the prompt out of reach.
    starts.extend(("1) ", "a \u2013 ", "- sudo \\\n -E ", '"Run sudo -E ', "(Use env "))
    starts.append("- docker exec " + "--env LONG_SETTING_NAME=some-value " * 5 + "-it c ")
    # An encoded prompt, blank or path.
    starts.extend(
        ("&gt; ", "%25 ", "&#35; ", "- sudo&#32;-E ", "- env%20", "- %2E/", "- env\u200b ")
    )
    examples = [(start + client, value) for start in starts]
    examples.extend(
        (start + "mysql -p" + value, value)
        for start in ("% ", "- env ", "- podman exec -it c ", "- ./")
    )
    # The output can repeat the decoded value.
    encoded = f"%{ord(value[0]):02X}" + value[1:]
    examples.append(("- sudo&#32;-E redis-cli -a " + encoded, value))
    # The quotes of a nested shell are escaped.
    examples.extend(
        (start + ' redis-cli -a \\"' + value + '\\"' + end, value)
        for start, end in (("- env", ""), ('bash -c "env', '"'), ('x "sudo -E', ' --raw"'))
    )
    examples.append(('bash -c "docker exec -it c mysql -p\\"' + value + '\\""', value))
    examples.append(('<a title="sudo&#32;-E ' + client + '">x</a>', value))
    # A host or another option can itself name a client.
    examples.extend(
        ("- redis-cli " + option + "http -a " + value, value)
        for option in (
            "--host=",
            "--host = ",
            "-h=",
            "--user=mysql --host=",
            "--hostname=",
            "--uri=redis://",
            "-H ",
            "--host&#61;",
            "--host%3D",
        )
    )
    return examples


# Each client named as its own host or user, just before its password.
NESTED_LOGINS = (
    ("redis-cli", "redis-cli -h redis-cli -a {}"),
    ("mysql", "mysql -u root -h mysql -p{}"),
    ("docker", "docker login -u docker -p {}"),
    ("http", "http --user http -a joe:{}"),
    ("https", "https -h https -a joe:{}"),
    ("xh", "xh --host xh -a joe:{}"),
    ("sshpass", "sshpass -p {} ssh sshpass"),
)
NESTED_SHELLS = {
    "redis-cli": "redis-cli -x ",
    "mysql": "mysql -e ",
    "docker": "docker exec -it c sh -c ",
    "http": "http -v ",
    "https": "https --body ",
    "xh": "xh -b ",
    "sshpass": "sshpass -e ssh host ",
}


def nested_quote(inner: str, style: str) -> str:
    """One more quoted argument around a command, as a shell would need it."""
    if style == "single":
        return "'" + inner.replace("'", "'\\''") + "'"
    if style == "percent":
        return "%22" + inner.replace("%", "%25").replace(" ", "%20") + "%22"
    text = '"' + inner.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return text.replace('"', '\\"') if style == "escaped" else text


def nested_examples() -> list[tuple[str, str]]:
    """Every client inside every other client's quoted argument, one to three
    levels deep, on either side of another command."""
    choose = random.Random(1937)
    alphabets = (
        "abcdefghijklmnopqrstuvwxyz",
        "0123456789",
        "0123456789abcdef",
        "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789",
    )
    examples = []
    places = itertools.cycle(itertools.product((" && ", " | ", "; ", "\n"), (False, True)))
    for (outer, shell), (inner, login), levels in itertools.product(
        NESTED_SHELLS.items(), NESTED_LOGINS, (1, 2, 3)
    ):
        for style in ("double", "single", "escaped", "percent"):
            if style == "percent" and levels == 3:
                # Compass reads two layers of percent escapes.
                continue
            alphabet = choose.choice(alphabets)
            value = "q" + "".join(choose.choices(alphabet, k=choose.randint(7, 24)))
            raw = login.format(value)
            for level in range(levels):
                kind = style if style == "percent" or level + 1 < levels else "double"
                if style == "single":
                    kind = "double" if level % 2 else "single"
                if style == "escaped" and levels == 1:
                    kind = "escaped"
                wrapper = shell if level + 1 == levels else NESTED_SHELLS[inner]
                raw = wrapper + nested_quote(raw, kind)
            between, after = next(places)
            other = choose.choice(("docker ps", "http :80", "echo ready"))
            raw = other + between + raw if after else raw + between + other
            examples.append((("" if outer == "docker" else "$ ") + raw, value))
    return examples


# A login inside another command's quoted option, with its own quote left open, and whether
# the line is one `sh -c` script or split into words.
OPEN_NESTED = (
    ('redis-cli -e"mysql -u me -a \'{}" x', True),
    ('redis-cli --host="http GET x -a \'{}" x', True),
    ('redis-cli x "redis-cli -a \'{}" && ls', True),
    ("mysql --init-command='redis-cli -a \"{}' && ls", True),
    ('sshpass --opt="redis-cli -p \'{}\\" x', False),
    ('sshpass -p\\"http --host=redis-cli -p \'{}\\" x', False),
    ('sh -c "curl --password \'{}" && ls', True),
    ('password="\\nredis-cli x "redis-cli -a \'{}" && ls', True),
)
# A later argument closes the stray quote.
REOPENED_NESTED = (
    ("redis-cli x \"redis-cli -a '{}\" && echo 'hi'", True),
    ("mysql -e \"time redis-cli -a '{}\" && echo 'hi'", True),
)

# Nested quoting where counting the newly hidden part would move the output cut back.
MANGLED_NESTED = (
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


# Nested logins inside a substitution, each value's length, and how much older output `main`
# showed with 0 and 29 characters after the line. Searching for their logins in the first pass
# showed up to 31 more.
SUBSTITUTED_NESTED = (
    (
        'echo "$({})"',
        "mysql -a \\'-a me:'{}\\'; $ mysql -h mysql -p\\\"-u me {}\\' ",
        (4, 8),
        (110, 81),
    ),
    (
        "echo `{}`",
        "docker login -p\\\"{}\\'. && docker login --host=docker exec c -h {} && ls\n",
        (12, 4),
        (95, 66),
    ),
    (
        "echo $({})",
        "env mysql -p \"-a 'env mysql -p\\\"{} x && echo 'hi'; env mysql -a me:'{} mysql -p\" x\n",
        (6, 8),
        (56, 27),
    ),
    (
        "cat <({})",
        (
            "$ mysql -h mysql -p\\\"http -u me - redis-cli -a {}\\'\n"
            "- redis-cli --host=\"-a \\'- redis-cli -a \"{}' x' x; "
        ),
        (12, 12),
        (58, 29),
    ),
)
# Quoted once more for another shell, as a session runs it.
NESTED_CALL = "ssh h " + shlex.quote('redis-cli x "redis-cli -a \'{}" && ls')


def script_words(raw: str, *, script: bool) -> list[str]:
    return ["sh", "-c", raw] if script else raw.split()


def nested_login_value(seed: str) -> str:
    """Letters and one digit, so no reader takes it for a word."""
    letters = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ"
    return "".join(random.Random(seed).choices(letters, k=13)) + "7"


def called(command: str) -> value_scrub.MaskedValues:
    """The values a session keeps from one command it ran."""
    values = shell_calls._ShellCall(0.0, "", {"command": command}).masked_values
    return value_scrub.MaskedValues(values, values.added)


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


def launched_chain_examples() -> list[tuple[str, str]]:
    """Logins after another command, or a client an option names by accident."""
    _, value, _ = spelling("b00000")
    login = "mysql -h mysql -p" + value
    examples = [
        (start + login, value)
        for start in (
            "$ docker compose up -d\n$ sudo -E ",
            "- docker ps\n- sudo -E ",
            "$ docker compose up -d && sudo -E ",
            "$ docker ps; env -i ",
            "$ http :80 | sudo -E ",
            "- docker exec -it c sudo -E ",
            "- docker exec -it c sudo -u mysql ",
            "- docker exec -it c sudo -u mysql -E ",
            "- docker compose exec db env -i ",
            # A launcher starts the text, or sits far before the client. The
            # word after an unknown option can be the container.
            "sudo -E ",
            "watch -d ",
            "ssh host ",
            # An option's own value, before a container or a host.
            "$ docker run -it -v /a:/b c ",
            "$ ssh -i k host ",
            "- docker exec " + "--env LONG_SETTING_NAME=some-value " * 6 + "-it c ",
            "$ docker compose exec -T db ",
        )
    ]
    examples.extend(
        (raw + value, value)
        for raw in (
            "- mysql -D mysql -u root -p",
            '- redis-cli -n "a;b" --host=http -a ',
            "docker exec c sh -c 'mysql --host=mysql -p",
            "docker exec c sh -c 'cd /x; mysql --host=mysql -h mysql -p",
            "$ docker run --rm --network=host -it redis redis-cli --host=http -a ",
            # A quote that never closes, and steps that end at another command.
            '"mysql -e \\"http -n docker -p\'',
            "$ docker ps; sudo -h mysql --host=mysql -p",
            "- docker exec -it c sudo -E mysql --host=mysql -p",
        )
    )
    # The decoded reading keeps the chain the plain one always had.
    examples.extend(
        (raw.replace("{}", value), value)
        for raw in (
            "$%20mysql%20-h%20mysql%20-p$'ab%20{}'",
            'docker exec c sh -c "mysql%20-h%20mysql%20-p{}"',
        )
    )
    return examples


def decoded_mark_examples() -> list[tuple[str, str]]:
    """An encoded mark inside a value. Only the whole decoded value is
    registered for an echo, not the half after the mark."""
    _, value, _ = spelling("b00000")
    return [
        (raw + value, value)
        for raw in (
            "- mysql -h&#32;mysql -pab&amp;",
            "- mysql -h&#32;mysql -pab&#59;",
            "$ redis-cli&nbsp;-h&nbsp;http&nbsp;-a&nbsp;ab%26",
        )
    ]


def unclosed_chain_examples() -> list[tuple[str, str]]:
    """An unclosed quote on a client that names another, then more lines."""
    _, value, _ = spelling("b00000")
    return [
        (start + client + option + "http " + flag + between + value, value)
        for start, (client, flag), option, between in itertools.product(
            ("'", '"', '\\"', ">'"),
            (("redis-cli", "-a"), ("docker login", "-p")),
            (" -h ", " -u ", " --host "),
            (" ' \"secret\\n", " secret\\n"),
        )
    ]


def swallowed_label_examples() -> list[str]:
    """A label or flag in the rest of a line an unclosed quote hides, with the
    value it announces on the next line."""
    lines = [
        start + client + q + word + 'Api-Key:\nO\\" '
        for start, client, q, word in itertools.product(
            ("\\", "'", '"', ">"), ("mysql -p", "docker login -p"), ("'", '"'), ("g ", "i ")
        )
    ]
    lines.extend(
        start + "redis-cli -a" + q + word + "-a\n"
        for start, q, word in itertools.product(("'", '"'), ("'", '"'), ("g ", "i "))
    )
    lines.extend(start + "redis-cli -a'redis-cli -a \"Y\n" for start in ("'", ">", "\\"))
    lines.extend(
        start + "redis-cli " + option + " http -a\nkey\\n"
        for start, option in itertools.product(("'", '"', '\\"', ">'"), ("-h", "-u", "--host"))
    )
    return lines


def ordinary_login_neighbours() -> list[tuple[str, str]]:
    """Words beside a client that are not its password."""
    examples = [
        (start + "mysql -p48213:3306 mysql:8", "48213")
        for start in (
            "$ docker run -d --name ",
            "$ docker run -d -e A=b --name ",
            "$ docker run -v /d:/var --name ",
            "$ docker run -d -e A=b -v /d:/var --network ",
            "$ docker run --env A=b --volume /d:/var --hostname ",
            "$ podman run --label a=b -u me --name ",
        )
    ]
    examples.extend(
        (start + "mysql -p48213", "48213")
        for start in (
            "$ ssh -i k ",
            "$ ssh -o A=b ",
            "$ ssh -L 1:h:2 -i k ",
            # The client is a host or a container here, whoever runs it.
            "$ sudo -u deploy ssh ",
            "$ sudo -u deploy docker run ",
            "$ ssh host -l ",
        )
    )
    for client in ("mysql -p", "docker login -p", "redis-cli -a"):
        examples.append(("- " + client + "'s prompt is safer than history", "history"))
        examples.append(("- env " + client + "'s\nprompt keeps history", "history"))
    # The option after an inner quoted argument belongs to the client there.
    examples.append(('- docker login -e \\"http x\\" redis-cli -p 48213', "48213"))
    for quote_char in ('"', '\\"'):
        for launcher in ("env ", "sudo -E ", "docker exec -it c "):
            fields = ("cmd", launcher + "redis-cli -a demovalue", "next", "history")
            cmd, run, key, word = (quote_char + field + quote_char for field in fields)
            examples.append(("{" + cmd + ":" + run + "," + key + ":" + word + "}", "history"))
            examples.append(("[" + cmd + "," + run + "," + word + "]", "history"))
    return examples


def unclosed_examples() -> list[tuple[str, str]]:
    """A quote that opens on a client name, or on the flag, and never closes."""
    _, value, _ = spelling("b00000")
    return [
        (start + q + word + value + end, value)
        for start, q, word, end in itertools.product(
            ("- redis-cli -a ", "- redis-cli -a=", "- mysql -p", "- docker login -p "),
            ("'", '"'),
            ("http ", "http mysql ", "one "),
            ("", "`", ";", ")"),
        )
    ]


def colour_pair_examples() -> list[tuple[str, str]]:
    _, value, _ = spelling("b00000")
    escapes = ("\x1b", "%1B", "%1b", "&#27;", "&#x1b;", "\\u001b", "%251B", "&amp;#27;")
    examples = [
        ("--service-key" + first + "[1m" + second + "[39m" + gap + value, value)
        for first, second, gap in itertools.product(escapes, escapes, (" ", ""))
    ]
    examples.extend(
        ("--token" + "".join(escape + "[1m" for escape in run) + " " + value, value)
        for run in (("%1B",) * 3, ("&#27;", "%1B", "\\u001b", "\x1b"))
    )
    examples.extend(
        ("--token%1B[1m" + gap + "%1B[39m " + value, value)
        for gap in ("\u200b", "&#8203;", "<b>", " ")
    )
    examples.extend(("--token%1B[0m" + gap + "%1B[39m" + value, value) for gap in ("", " "))
    return examples


def webhook_examples() -> list[tuple[str, str]]:
    """Closing marks around a webhook, with the bare value echoed."""
    _, value, _ = spelling("b00000")
    examples = [
        (lead + "https://" + host + value + end, value)
        for lead, host, end in itertools.product(
            ("(", "[("),
            ("hooks.slack.com/services/T/B/", "discord.com/api/webhooks/123/"),
            (")]", ");", "):", ")!", ")?", ")}", ")**", ")_", ")\u3002", "]", ";", ":"),
        )
    ]
    examples.extend(
        ("(https://hooks.slack.com/services/T/B/" + value + end, value)
        for end in ("%29%5D", "&#41;&#93;", "%29%3B", "\u200b)]", ");then", ")],[x](y)")
    )
    examples.append(("(https://discord.com/api/webhooks/123/" + value + "_-)]", value + "_-"))
    examples.append(("(https://hooks.slack.com/services/T/B/" + value + "-)]", value))
    examples.append(("(https://hooks.slack.com/services/T/B/x?key=" + value + ")]", value))
    return examples


def public_shape_examples() -> list[tuple[str, str, bool]]:
    """A public shape beside a key, and whether a reader may see it. The
    header can fold, wrap or stay quoted around it, so only a shape at the
    visible end of the header line is public."""
    _, value, parts = spelling("b00000")
    short = parts[0][:6].lower()
    longer = short + parts[1][:-2].lower()
    tail = parts[2] + "=="
    label = "X-Api-Key: " + value
    examples = []
    for shape in (
        "/v1/" + short + "/" + short,
        "--" + longer + "-" + short,
        short + "/" + longer + ".txt",
        "api.example.com/v1/" + short,
    ):
        for before, after in (
            (label + "\r\n ", "\r\n " + tail),
            (label + "\n\t", "\n\t" + tail),
            (label + "\u2028 ", "\u2028 " + tail),
            (label + "\r\n", "\r\n " + tail),
            (label + " ", " " + tail),
            (label + " ", " next"),
            ("curl -H '" + label + "\n", "\n" + tail + "'"),
            ('curl -H "' + label + "\r\n", "\r\n" + tail + '"'),
            (label + " '", ""),
            ("Don't send " + label + " '", ""),
        ):
            examples.append((before + shape + after, shape, False))
        examples.extend((label + gap + shape, shape, True) for gap in (" ", "\r\n"))
        # Withhold when the start of a long header line is out of reach.
        examples.append(("ordinary words " * 40 + label + " " + shape, shape, False))
    # Only a two-letter language choice is a public endpoint query.
    examples.extend(
        ("Endpoint=https://example.org/?lang=" + word + ";AccountKey=" + "q" * 24, word, False)
        for word in (short, longer)
    )
    return examples


def folded_shape_examples() -> list[tuple[str, str]]:
    """A shape on a folded continuation line ends the header value. Only
    the line structure says so, which a flattened argv no longer has."""
    _, value, parts = spelling("b00000")
    short = parts[0][:6].lower()
    return [
        ("X-Api-Key: " + value + fold + shape, shape)
        for fold, shape in itertools.product(
            ("\r\n ", "\n\t", "\u2028 "),
            ("/v1/" + short + "/" + short, "--" + short + "-" + short + "-" + short),
        )
    ]


def header_phrase_examples() -> list[tuple[str, str]]:
    """A short key fragment beside known header wording, on either side."""
    _, value, parts = spelling("b00000")
    examples: list[tuple[str, str]] = []
    for fragment in (parts[0][:4].lower(), parts[1][:-2].lower(), parts[0][:6].lower()):
        for label, gap in itertools.product(("X-Api-Key: ", "AccountKey="), (" ", "\r\n ", "\n")):
            examples.extend(
                (label + value + gap + phrase + " Authorization: header", fragment)
                for phrase in (
                    fragment + " with the usual",
                    fragment + " along with the usual",
                    "Next steps for " + fragment,
                    "along with the usual " + fragment,
                )
            )
    return examples


def readable_neighbours() -> list[tuple[str, str]]:
    """Ordinary words after formatting or a quoted search pattern."""
    examples = [
        ("--service-key\x1b[0m\x1b" + reset + gap + "Never deploy.", "Never")
        for reset, gap in itertools.product(("[m", "[39m", "[31m", "[1m"), ("\r\n", "\n"))
    ]
    # A second colour without its own escape is printed text.
    examples.extend(
        (flag + " history", "history")
        for flag in ("--service-key\x1b[1m[39m", "--token\x1b[31m[39m", "--service-key%1B[1m[39m")
    )
    examples.extend(
        ("grep -e " + q + pattern + q + " -a README.md", "README.md")
        for q, pattern in itertools.product(
            ("'", '"'),
            (
                "Run redis-cli usage",
                "sudo redis-cli usage",
                "Run /usr/bin/redis-cli usage",
                "use redis-cli help",
            ),
        )
    )
    return examples


def ordinary_launchers() -> list[tuple[str, str]]:
    """Text around a client that no prompt or launcher starts."""
    examples = [
        (lead + " redis-cli -a history", "history")
        for lead in (
            "- docker",
            "$ kubectl",
            "<br />",
            "5 %",
            "cost$",
            "100%",
            "- the env",
            "- env vars for",
            "- docker image",
            "- docker exec",
            "- docker pull",
            "$ man",
            "$ sudo -E man",
            "$ sudo -u root apt install",
            "- docker exec -it c which",
            "$ ssh -t host man",
            "x sudo -E",
            "see x</b>",
            "grep -e Run sudo",
        )
    ]
    examples.extend((lead + "redis-cli -a history", "history") for lead in ("- x=", "- env,"))
    # Text masked earlier can have lost its closing quote.
    examples.append(('- mysql -p"' + patterns.SECRET_MARKER + " history", "history"))
    examples.extend(
        ("grep -e " + q + pattern + q + " -a README.md", "README.md")
        for q, pattern in itertools.product(
            ("'", '"'),
            (
                "% redis-cli usage",
                "# redis-cli usage",
                "$ redis-cli usage",
                "env redis-cli usage",
                "sudo -E redis-cli usage",
                "docker exec -it c redis-cli usage",
                "./redis-cli usage",
            ),
        )
    )
    return examples


def check_header_readings() -> None:
    for raw, shape, public in public_shape_examples():
        for surface, shown in render(raw, shape).items():
            if (shape in shown) != public:
                raise AssertionError(f"public shape {public} on {surface}")
    for raw, shape in folded_shape_examples():
        for surface, shown in render_text(raw, 4096).items():
            if shape in shown:
                raise AssertionError(f"folded shape visible on {surface}")
    check_header_neighbours()


def check_header_neighbours() -> None:
    for raw, fragment in header_phrase_examples():
        for surface, shown in render(raw, fragment).items():
            if fragment in shown:
                raise AssertionError(f"key fragment visible on {surface}")
    for raw, word in readable_neighbours():
        for surface, shown in render(raw, word).items():
            if word not in shown:
                raise AssertionError(f"ordinary word hidden on {surface}")
    for raw, word in ordinary_launchers():
        for surface, shown in render_text(raw, 4096).items():
            if word not in shown:
                raise AssertionError(f"ordinary launcher word hidden on {surface}")


class CommandReaders(unittest.TestCase):
    def check_command(
        self, raw: str, echo: str, parts: tuple[str, ...], *, unfinished: bool = False
    ) -> None:
        after = "\r\nDone." if unfinished else " Done."
        for lead, tail in (("", ""), ("Opening. ", after), ("", "\r\nDone.")):
            text = lead + raw + tail
            answers = render(text, echo)
            argv = ["cmd", lead + raw, *tail.split()]
            answers["argument"] = " ".join(word_masks.mask_words(argv))
            answers["repeat"] = value_scrub.scrub_values(echo, word_masks.masked_values(argv))
            for surface, shown in answers.items():
                with self.subTest(surface=surface, position=len(text)):
                    self.assertTrue(hidden(shown, parts))
                    if tail and surface not in ("echo", "repeat"):
                        if unfinished and surface in ("words", "argument"):
                            # split() erased the only evidence that the quote ended.
                            continue
                        if tail.startswith("\r") and surface in ("model", "direction"):
                            # A wrapped credential can include the next line.
                            continue
                        self.assertTrue("Done." in shown)

    def test_readers_keep_pasted_values_private_beside_the_next_sentence(self) -> None:
        _, _, parts = spelling("b00000")
        for i, (raw, echo) in enumerate(pasted_examples()):
            with self.subTest(case=i):
                self.check_command(raw, echo, parts)

    def test_readers_keep_the_last_piece_of_a_formatted_command_private(self) -> None:
        _, value, parts = spelling("b00000")
        for gap in ("&#32;", "%20", "\u200b ", "\\\r\n "):
            for i, raw in enumerate(
                (
                    "- sudo redis-cli " + gap + "-a " + value,
                    "- redis-cli -h http " + gap + "-a '" + value + "'",
                )
            ):
                with self.subTest(case=i, gap=gap):
                    self.check_command(raw, value, parts)
        for sep in ("%3D", "&#61;", "\u200b="):
            body = " ".join(parts)
            with self.subTest(separator=sep):
                self.check_command(
                    "AccountKey" + sep + body + "== Authorization: Bearer " + "q" * 24,
                    parts[-1],
                    parts,
                )

    def test_readers_keep_a_shell_argument_private_through_its_line_break(self) -> None:
        check_shell_arguments()

    def test_readers_keep_public_arguments_in_the_title_and_output(self) -> None:
        _, value, parts = spelling("b00000")
        for word in (
            "api.example.com/v1/users",
            "--connect-timeout",
            "build/report-output.json",
            "README.md",
        ):
            cmd = (
                "grep redis-cli -a "
                if word == "README.md"
                else "curl -H 'X-Api-Key: " + value + "' "
            )
            call = shell_calls._ShellCall(1.0, "/w", {"command": cmd + word})
            part = call.parts[0]
            for shown in (
                shell_lexer._check_line(part.words, part.raw, results=call.redactions),
                check_results._scrubbed_tail("See " + word, call.masked_values),
            ):
                with self.subTest(word=word):
                    self.assertTrue(word in shown)
                    self.assertFalse(any(p in shown for p in parts))

    def test_readers_keep_paths_and_instructions_after_a_key(self) -> None:
        _, value, _ = spelling("b00000")
        for label, gap, phrase, tail in (
            ("X-Api-Key: ", " ", "/v1/projects/metrics", ""),
            ("X-Api-Key: ", "\r\n", "src/components/Header.tsx", ""),
            ("Send X-Api-Key: ", " ", "along with the usual", " Authorization: header"),
            ("AccountKey=", "\n", "Next steps for", " Authorization:"),
        ):
            for surface, shown in render(label + value + gap + phrase + tail, phrase).items():
                with self.subTest(phrase=phrase, surface=surface):
                    # A title-case word immediately across a line break can
                    # still be the tail of the assignment in model prose.
                    public = (
                        "steps for"
                        if phrase.startswith("Next") and surface in ("model", "direction")
                        else phrase
                    )
                    self.assertTrue(public in shown)
                    self.assertFalse(value in shown)

    def test_readers_keep_a_public_language_query_beside_a_hidden_key(self) -> None:
        _, value, parts = spelling("b00000")
        for suffix in ("", "/a", "/a?lang=en", "/?lang=fr", "?lang=en"):
            endpoint = "https://example.org" + suffix
            for raw in (
                "Endpoint=" + endpoint + ";ACCOUNTKEY=" + value + ";Region=east",
                "AccountKey=" + value + ";Endpoint=" + endpoint,
            ):
                for surface, shown in render(raw, endpoint).items():
                    with self.subTest(suffix=suffix, surface=surface):
                        self.assertTrue(endpoint in shown)
                        if surface != "echo":
                            self.assertTrue(hidden(shown, parts))
                self.assertTrue(
                    hidden(value_scrub.scrub_values(value, word_masks.masked_values([raw])), parts)
                )

    def test_readers_keep_ambiguous_fields_and_wrapped_fragments_private(self) -> None:
        _, value, parts = spelling("b00000")
        for suffix in (
            "/" + value + "?lang=en",
            "/a?lang=" + value,
            "/?lang=en&x=" + value,
            "/?lang=en%26x%3D" + value,
            "/?lang=en;" + "Other=" + value,
        ):
            raw = "Endpoint=https://example.org" + suffix + ";ACCOUNTKEY=" + "q" * 24
            RequestCorpus().check_private(raw, value, "model direction words0 words1")
        for gap in (" ", "\r\n"):
            for arg in (
                value,
                "/v1/projects/" + value,
                "--connect-timeout=" + value,
                "src/" + value + ".tsx",
            ):
                for shown in render("X-Api-Key: demo" + gap + arg, arg).values():
                    self.assertTrue(hidden(shown, parts))
            for label in ("AccountKey=", "X-Api-Key: "):
                body = gap.join(parts)
                for shown in render(
                    label + body + gap + "Authorization: header", parts[-1]
                ).values():
                    self.assertTrue(hidden(shown, parts))

    def test_readers_keep_each_quoted_or_encoded_tail_private(self) -> None:
        _, value, parts = spelling("b00000")
        for q in ("'", '"'):
            body = " http ".join(parts)
            for cue in ("- mysql -p", "- redis-cli -a="):
                with self.subTest(quote=q, cue=cue):
                    self.check_command(cue + q + body + q, body, parts)
            for gap in (" ", "\r\n"):
                body = gap.join(parts) + "=="
                with self.subTest(quote=q, gap=gap):
                    self.check_command(
                        "AccountKey=" + q + body + q + " Authorization: Bearer " + "q" * 24,
                        body,
                        parts,
                    )
        for esc in ("%1B", "&#27;", "\x1b[1m\x1b"):
            with self.subTest(escape=esc):
                self.check_command("--service-key" + esc + "[39m " + value, value, parts)
        for end in ("%29.", "&#41;.", "\u200b).", ")."):
            for suffix in ("", ")"):
                with self.subTest(end=end, suffix=suffix):
                    self.check_command(
                        "(https://hooks.slack.com/services/T/B/" + value + end,
                        value + suffix,
                        parts,
                    )

    def test_readers_never_see_older_output_when_a_new_echo_shortens_the_tail(self) -> None:
        _, value, parts = spelling("b00000")
        long = parts[1] * 42
        for i, (raw, echo) in enumerate(
            (
                ("- redis-cli -a " + long + ".", long),
                ("- redis-cli -a 'abc http " + long + "'", long),
                ("(https://hooks.slack.com/services/T/B/" + long + ").", long),
                ("AccountKey=demo " + long + "== Authorization: header", long),
                ("AccountKey=demo " + long + "== Authorization: header", long + "=="),
                ("AccountKey=demo " + long + "== Authorization: header", " " + long + "=="),
                ("--token\u200b\x1b[31m " + long, long),
                ("--token%1B[1m%1B[39m " + long, long),
                ("- sudo -E redis-cli -a " + long, long),
                ("% redis-cli -a " + long, long),
                ("- redis-cli --host=http -a " + long, long),
                ("- redis-cli -a 'http " + long, long),
                ("(https://hooks.slack.com/services/T/B/" + long + ")]", long),
                ("-&#32;$HOME/bin/sshpass&#32;-p " + long, long),
                ("%&#32;redis-cli&#32;-a 'http " + long, long),
            )
        ):
            with self.subTest(case=i):
                aliases = word_masks.masked_values(raw.split())
                shown = check_results._scrubbed_tail(value + " " + echo, aliases)
                self.assertTrue(hidden(shown, parts))

    def test_readers_keep_unidentified_query_fields_and_opaque_routes_private(self) -> None:
        _, value, parts = spelling("b00000")
        route = "/" + parts[0][:-2].lower()
        for suffix in (
            route,
            route + "?lang=en",
            "/?lang=en&next=" + value,
            "/?x=" + value,
            "/?lang=en%2C" + value,
            "/?lang=en\u200b" + value,
        ):
            raw = "Endpoint=https://example.org" + suffix + ";AccountKey=" + "q" * 24
            for name, shown in render(raw, "https://example.org" + suffix).items():
                with self.subTest(surface=name):
                    self.assertFalse(route in shown or any(p in shown for p in parts))

    def test_readers_keep_a_colour_example_without_an_escape_and_a_search_with_options(
        self,
    ) -> None:
        for raw in (
            "--token\u200b[31m history",
            "git log -p\x1b[31m history",
            "grep -e Run redis-cli -a history",
        ):
            for name, shown in render_text(raw, 4096).items():
                with self.subTest(surface=name):
                    self.assertTrue("history" in shown)

    def test_readers_keep_a_leading_client_inside_the_quoted_value(self) -> None:
        _, value, parts = spelling("b00000")
        for intro in ("- redis-cli -a ", "- mysql -p", "- docker login -p "):
            body = "http " + value
            self.check_command(intro + '"' + body + '"', body, parts)

    def test_readers_keep_a_short_wrapped_fragment_before_header_instructions_private(self) -> None:
        _, value, parts = spelling("b00000")
        fragment = parts[0][:-2].lower()
        for tail in (" along with the usual", " steps for", " with the usual"):
            raw = "X-Api-Key: " + value + " " + fragment + tail + " Authorization: header"
            for shown in render(raw, fragment).values():
                self.assertFalse(fragment in shown)

    def test_readers_keep_the_original_echo_when_an_operand_has_two_readings(self) -> None:
        _, value, parts = spelling("b00000")
        for raw, echo in (
            ("- redis-cli -a '" + value + " http tail'", value + " "),
            ("- redis-cli -a " + value + ".", value + "."),
            ("--token\u200b\x1b[31m$" + value, "[31m$" + value),
            ("--token\u200b\x1b[31m$" + value, "$" + value),
        ):
            self.check_command(raw, echo, parts)
        for words in (
            ["grep", "redis-cli -a " + value, "-a", "README.md"],
            ["grep", "redis-cli", "-a", value],
        ):
            self.assertTrue(hidden(" ".join(word_masks.mask_words(words)), parts))
            self.assertTrue(
                hidden(value_scrub.scrub_values(value, word_masks.masked_values(words)), parts)
            )

    def test_readers_keep_the_instruction_after_a_colour_change_on_its_own_line(self) -> None:
        for reset in ("[m", "[39m", "[31m"):
            text = "--service-key\u200b\x1b" + reset + "\r\nNever deploy."
            for name, shown in render_text(text, 4096).items():
                if name != "direction":
                    with self.subTest(surface=name):
                        self.assertTrue("Never deploy." in shown)

    def test_readers_keep_an_opaque_tail_when_punctuation_looks_like_an_argument_end(self) -> None:
        _, value, _ = spelling("b00000")
        for piece in ("--connect-timeout", "/v1/projects/metrics", "src/components/Header.tsx"):
            for prefix, suffix in (("'", "'"), ("", ","), ("", ":"), ("", '"')):
                raw = "X-Api-Key: " + value + " " + prefix + piece + suffix
                for shown in render(raw, piece).values():
                    self.assertFalse(piece in shown)

    def test_readers_see_a_public_shape_only_where_the_header_line_ends(self) -> None:
        for raw, shape, public in public_shape_examples():
            for surface, shown in render(raw, shape).items():
                with self.subTest(raw=raw, surface=surface):
                    self.assertEqual(public, shape in shown)

    def test_readers_keep_the_end_of_a_folded_header_private(self) -> None:
        for raw, shape in folded_shape_examples():
            for surface, shown in render_text(raw, 4096).items():
                with self.subTest(raw=raw, surface=surface):
                    self.assertFalse(shape in shown)

    def test_readers_keep_a_short_fragment_private_on_either_side_of_header_wording(self) -> None:
        for raw, fragment in header_phrase_examples():
            for surface, shown in render(raw, fragment).items():
                with self.subTest(raw=raw, surface=surface):
                    self.assertFalse(fragment in shown)

    def test_readers_keep_words_after_a_colour_sequence_or_a_quoted_search(self) -> None:
        for raw, word in readable_neighbours():
            for surface, shown in render(raw, word).items():
                with self.subTest(raw=raw, surface=surface):
                    self.assertTrue(word in shown)
        # A dollar prompt needs a space before it to introduce a client.
        for raw in ("cost$ redis-cli -a history", "a$ redis-cli -a history"):
            for surface, shown in render_text(raw, 4096).items():
                with self.subTest(raw=raw, surface=surface):
                    self.assertTrue("history" in shown)

    def test_readers_never_see_older_output_when_an_endpoint_query_is_hidden(self) -> None:
        _, value, parts = spelling("b00000")
        long = parts[1] * (check_results.TOOL_REPORT_TAIL_CHARS // len(parts[1]) + 9)
        for query in ("?other=", "/a?lang=en&x="):
            raw = "Endpoint=https://example.org" + query + long + ";AccountKey=" + value
            none: list[str] = []
            for aliases in (none, word_masks.masked_values([raw])):
                with self.subTest(query=query, aliases=bool(aliases)):
                    shown = check_results._scrubbed_tail(parts[0] + " " + raw, aliases)
                    self.assertTrue(hidden(shown, parts))

    def test_readers_keep_the_next_line_after_a_split_operand_when_nothing_owes_it(self) -> None:
        _, value, parts = spelling("b00000")
        for operand, prefix in itertools.product(
            (",=" + value, "=" + value, ", " + value),
            (["pytest", "--token", ",", "="], ["pytest", "--token", ",="]),
        ):
            words = [*prefix, operand + "\nNever deploy."]
            with self.subTest(words=words):
                self.assertTrue("Never" in " ".join(word_masks.mask_words(words)))
                shown = value_scrub.scrub_values(
                    operand + "\nNever deploy.", word_masks.masked_values(words)
                )
                self.assertTrue("Never" in shown)
        for prefix in (
            ["cmd", "--service-key", ","],
            ["cmd", "--token", "=", ","],
            ["cmd", "--token", "\u200b="],
            ["cmd", "X-Api-Key:"],
        ):
            words = [*prefix, parts[0] + "\nNever deploy."]
            with self.subTest(words=words):
                self.assertTrue("Never" in " ".join(word_masks.mask_words(words)))

    def test_readers_keep_a_login_private_behind_any_prompt_launcher_or_path(self) -> None:
        _, _, parts = spelling("b00000")
        for raw, echo in launcher_examples():
            with self.subTest(raw=raw):
                self.check_command(raw, echo, parts)

    def test_readers_keep_a_login_private_inside_another_clients_quotes(self) -> None:
        for raw, value in nested_examples():
            for surface, shown in render(raw, value).items():
                with self.subTest(raw=raw.replace(value, "{}"), surface=surface):
                    self.assertTrue(value not in shown and patterns.SECRET_MARKER in shown)

    def test_readers_never_see_a_login_with_an_open_quote_where_output_repeats_it(self) -> None:
        choose = random.Random(1946)
        letters = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        for command, script in OPEN_NESTED + REOPENED_NESTED:
            for length in range(6, 24):
                value = "".join(choose.choices(letters, k=length))
                raw = command.format(value)
                words = script_words(raw, script=script)
                known = word_masks.masked_values(words)
                shown = {
                    "command": " ".join(word_masks.mask_words(words)),
                    "echo": value_scrub.scrub_values("echo " + value, known),
                    "tail": check_results._scrubbed_tail("value " + value + " ok", known),
                    "whole": check_results._scrubbed_tail(raw + "\n" + value, known),
                }
                for surface, text in shown.items():
                    with self.subTest(command=command, length=length, surface=surface):
                        self.assertTrue(value not in text and patterns.SECRET_MARKER in text)

    def test_readers_keep_the_words_a_closed_login_shares_with_its_output(self) -> None:
        # The inner quote is part of this value, so its first word is not one of its own.
        for lead in ("", 'say "hi\n'):
            known = word_masks.masked_values(["sh", "-c", lead + "- redis-cli -a 'pass\" word77'"])
            with self.subTest(lead=lead):
                self.assertEqual("pass it on", value_scrub.scrub_values("pass it on", known))
        closed = "- redis-cli -a 'word77' && run tests"
        known = word_masks.masked_values(["sh", "-c", closed])
        self.assertEqual((["word77"], frozenset()), (list(known), known.added))
        # A value with no quote of its own has not run past one.
        known = word_masks.masked_values(["sh", "-c", '-ptests"'])
        self.assertEqual("tests pass", value_scrub.scrub_values("tests pass", known))
        # A quote inside can open the next login's value. Nothing closes at it.
        for opening, label in (
            ("redis-cli -a \"docker login -p'word77 x", "docker login -p"),
            ("redis-cli --opt='redis-cli -a \"-u me -a \\'word77'", "-u me -a "),
        ):
            known = word_masks.masked_values(["sh", "-c", opening])
            with self.subTest(label=label):
                self.assertFalse({label, label.strip(), label + "\\"} & {*known, *known.added})

    def test_readers_never_see_older_output_because_a_nested_login_is_hidden(self) -> None:
        limit = check_results.TOOL_REPORT_TAIL_CHARS
        # Each older character is different, so any that shows counts once.
        older = "".join(chr(0x4E00 + i) for i in range(2 * limit))
        choose = random.Random(1942)
        nested = [command for command, _ in OPEN_NESTED + REOPENED_NESTED]
        hidden = 0
        for command in (*nested, *MANGLED_NESTED):
            for size in (4, 5, 6, 8, 12, 20):
                values = [
                    "".join(choose.choices("bcdfghjkmnpqrstvwxz2345", k=size))
                    for _ in range(command.count("{}"))
                ]
                raw = command.format(*values)
                for script in (True, False):
                    known = word_masks.masked_values(script_words(raw, script=script))
                    before = word_masks.EchoValues(list(known), known.earlier)
                    hidden += len(known.added)
                    for pad in (0, 29, 58):
                        output = older + raw + "\n" + "x" * pad
                        shown = set(check_results._scrubbed_tail(output, known))
                        cut = set(check_results._scrubbed_tail(output, before))
                        with self.subTest(command=command, script=script, size=size, pad=pad):
                            self.assertFalse(shown & set(older) - cut)
        self.assertGreater(hidden, 0)

    def test_readers_never_see_the_end_of_a_login_the_output_cut_falls_inside(self) -> None:
        limit = check_results.TOOL_REPORT_TAIL_CHARS
        value = "bcdfghjkmnpqrstvwxz2"
        known = word_masks.masked_values(["sh", "-c", OPEN_NESTED[2][0].format(value)])
        for left in range(1, len(value)):
            rest = " " + "x" * (limit - left - 1)
            shown = check_results._scrubbed_tail("older " + value + rest, known)
            with self.subTest(left=left):
                self.assertTrue(shown == patterns.SECRET_MARKER + rest)

    def test_readers_never_see_older_output_because_a_substitution_held_a_nested_login(
        self,
    ) -> None:
        older = "".join(chr(0x4E00 + i) for i in range(2 * check_results.TOOL_REPORT_TAIL_CHARS))
        choose = random.Random(2046)
        for wrapper, command, sizes, shown_before in SUBSTITUTED_NESTED:
            values = ["".join(choose.choices("bcdfghjkmnpqrstvwxz2345", k=size)) for size in sizes]
            raw = command.format(*values)
            known = called(wrapper.format(raw))
            for pad, before in zip((0, 29), shown_before, strict=True):
                shown = check_results._scrubbed_tail(older + raw + "\n" + "x" * pad, known)
                with self.subTest(command=command, pad=pad):
                    self.assertTrue(known.added)
                    self.assertEqual(before, sum(char in shown for char in older))

    def test_readers_never_see_a_nested_login_that_ran_in_a_substitution(self) -> None:
        for wrapper in ("echo $({})", "echo `{}`", "cat <({})", "echo $(echo $({}))"):
            value = nested_login_value(wrapper)
            known = called(wrapper.format(NESTED_CALL.format(value)))
            with self.subTest(wrapper=wrapper):
                self.assertFalse(value in check_results._scrubbed_tail(f"value {value} ok", known))

    def test_readers_never_see_a_longer_password_because_it_holds_a_nested_login(self) -> None:
        for command, quoted, detailed in (
            ("CREDS='{}' ./deploy", "{},-p{}", True),
            ("CREDS='{}' ./deploy", "{}:-p{}", True),
            ('CREDS="{}" ./deploy', "{},-p'{}'", True),
            ("sshpass -p'{}' ssh host", "{},-p{}", True),
            # The steps showed the longer password here before nested logins were read.
            ("CREDS='{}' ./deploy", "{}=-p{}", False),
        ):
            longer, login = nested_login_value(quoted), nested_login_value(command + quoted)
            whole = quoted.format(longer, login)
            known = value_scrub.joined_values(
                (called(NESTED_CALL.format(login)), called(command.format(whole)))
            )
            said = f"It used {whole} to deploy."
            answers = {
                "echo": value_scrub.scrub_values(said, known),
                "verdict": explained(said, known),
                "login alone": reading_maps._detail(f"It had {login} there.", known, False)[0],
            }
            if detailed:
                answers["steps"] = reading_maps._detail(said, known, False)[0]
            for surface, shown in answers.items():
                with self.subTest(command=command, quoted=quoted, surface=surface):
                    self.assertTrue(patterns.SECRET_MARKER in shown)
                    self.assertFalse(longer in shown or login in shown)

    def test_readers_never_see_a_small_word_more_because_a_nested_login_holds_it(self) -> None:
        # A prompt lets its own small words show, and only the older values decide which.
        prompt = f"agy -p 'Fake88x With with From from {nested_login_value('prompt')}'"
        mark = patterns.SECRET_MARKER
        for word, other in itertools.product(("With", "with", "From", "from"), ("", "Fake77x")):
            for form in ("{0}", "{0} {1}", "{1} {0}", "{1}{0}"):
                login = form.format(word, other).strip()
                known = value_scrub.joined_values(
                    (called(prompt), called(NESTED_CALL.format(login)))
                )
                before = value_scrub.MaskedValues(known)
                for said in (
                    f"It had {login} here.",
                    f"It ran mysql -p{login} first.",
                    f"It typed {login.replace(' ', chr(10))} and {word} too.",
                    f"It used me:{login}@host.",
                ):
                    for cap in (300, *range(8, 28)):
                        shown, held = explained(said, known, cap), explained(said, before, cap)
                        with self.subTest(login=login, said=said, cap=cap):
                            # The same answer with more of it masked, and nothing put back.
                            pieces = map(re.escape, shown.split(mark))
                            self.assertRegex(held, "(?s)^" + "(?:.*)".join(pieces) + "$")
        # A password that is the word itself is not shown, though a prompt holds it as well.
        for word in ("With", "From"):
            known = value_scrub.joined_values((called(prompt), called(NESTED_CALL.format(word))))
            with self.subTest(word=word):
                self.assertEqual(f"It had {mark} here.", explained(f"It had {word} here.", known))

    def test_readers_never_see_a_nested_login_before_a_redirect_a_full_stop_or_a_long_option(
        self,
    ) -> None:
        for raw in (
            'redis-cli x "redis-cli -a \'{}"> out.txt',
            'redis-cli x "redis-cli -a \'{}"< in.txt',
            'redis-cli x "redis-cli -a \'{}." && ls',
            f"redis-cli x \"redis-cli --note={'n' * 500} -a '{{}}\" && echo 'hi'",
        ):
            value = nested_login_value(raw)
            known = called("ssh h " + shlex.quote(raw.format(value)))
            with self.subTest(raw=raw):
                self.assertFalse(value in check_results._scrubbed_tail(f"value {value} ok", known))

    def test_readers_never_see_a_nested_login_in_output_another_command_printed_first(
        self,
    ) -> None:
        value = nested_login_value("cached")
        raw = f'redis-cli x "redis-cli -a \'{value}" && ls'
        known = word_masks.masked_values(["sh", "-c", raw])
        text = f"value {value} ok"
        # The older values alone leave it readable. That answer must not be reused.
        before = word_masks.EchoValues(list(known), known.earlier)
        self.assertTrue(value in check_results._scrubbed_tail(text, before))
        self.assertFalse(value in check_results._scrubbed_tail(text, known))

    def test_readers_get_no_output_when_the_search_for_a_nested_login_did_not_finish(self) -> None:
        value = nested_login_value("unfinished")
        raw = f'redis-cli x "redis-cli -a \'{value}" && ls'
        known = word_masks.masked_values(["sh", "-c", raw])
        real = value_scrub.scrub

        def unfinished(text: str, values: Iterable[str]) -> value_scrub.Scrubbed:
            done = real(text, values)
            return done if set(values) != {value} else done._replace(complete=False)

        with patch.object(value_scrub, "scrub", unfinished):
            shown = check_results._scrubbed_tail(f"value {value} ok", known)
        self.assertEqual(check_results.TAIL_WITHHELD, shown)

    def test_readers_keep_a_login_private_after_another_command_or_a_client_option(self) -> None:
        _, value, parts = spelling("b00000")
        for raw, echo in launched_chain_examples():
            for surface, shown in render(raw, echo).items():
                with self.subTest(raw=raw.replace(value, "{}"), surface=surface):
                    self.assertTrue(hidden(shown, parts))
        for raw, echo in decoded_mark_examples():
            for surface, shown in render(raw, echo).items():
                with self.subTest(raw=raw.replace(value, "{}"), surface=surface):
                    self.assertTrue(surface == "echo" or hidden(shown, parts))

    def test_readers_keep_the_line_after_an_unclosed_login_private(self) -> None:
        _, value, parts = spelling("b00000")
        for raw, echo in unclosed_chain_examples():
            for surface, shown in render(raw, echo).items():
                with self.subTest(raw=raw.replace(value, "{}"), surface=surface):
                    self.assertTrue(hidden(shown, parts))
        # Hiding the rest of a line must not take the label of the next value.
        # A direction review joins the lines, so it is the reader that shows it.
        plant = "".join(random.Random(1937).choices("bcdfghjklmnpqrstvwxz", k=16))
        for line in swallowed_label_examples():
            shown = render_text(line + plant, 4096)["direction"]
            with self.subTest(line=line):
                self.assertTrue(plant not in shown)

    def test_readers_keep_ports_possessives_and_the_next_field_beside_a_login(self) -> None:
        for raw, word in ordinary_login_neighbours():
            for surface in ("page", "clip", "row", "output"):
                with self.subTest(raw=raw, surface=surface):
                    self.assertTrue(word in render_text(raw, 4096)[surface])

    def test_readers_see_one_marker_and_no_stray_escape_for_a_login(self) -> None:
        marker = patterns.SECRET_MARKER
        for raw, shown in (
            ("- redis-cli -a ... history", "- redis-cli -a " + marker + " history"),
            ('Run \\"redis-cli -a demo\\" now', 'Run \\"redis-cli -a ' + marker + '" now'),
        ):
            for surface in ("page", "clip", "row", "output"):
                with self.subTest(raw=raw, surface=surface):
                    self.assertEqual(shown, render_text(raw, 4096)[surface])

    def test_readers_never_see_older_output_when_a_short_login_is_hidden(self) -> None:
        # A short value grows into the marker, which pushes the oldest words
        # out. Hiding more of the line must not pull them back. Characters
        # pushed out before the wider reading, for 1, 2, 3 and 5 characters,
        # without and with the command's own words.
        glued = ((8, 7, 6, 4), (8, 7, 5, 3))
        limit = check_results.TOOL_REPORT_TAIL_CHARS
        older = "".join(f"a{i:04d}" for i in range(60))
        for command, pushed in (
            ('- docker login -p"{} && river', glued),
            ('- mysql -p"{} && river', glued),
            ('- redis-cli -a"{} river', glued),
            ('$ env redis-cli -a {} && - mysql -p"{} river', glued),
            ('- sudo -E redis-cli -a \\"{}\\"', ((0, 0, 0, 0), (5, 4, 3, 1))),
            ('- redis-cli --host=http -a "{} river', ((0, 0, 0, 0), (0, 0, 0, 0))),
            ("- env redis-cli -a {}", ((0, 0, 0, 0), (0, 0, 0, 4))),
            ('"mysql -p\\"{} http', ((6, 5, 4, 2), (6, 5, 4, 2))),
            ('\'docker login -e \\"docker -p\\"{})', ((8, 8, 8, 8), (5, 4, 3, 1))),
            ('Run "redis-cli -a {}\\" river"', ((7, 6, 5, 3), (7, 5, 4, 2))),
        ):
            for argv, (at, size), pad in itertools.product(
                (False, True), enumerate((1, 2, 3, 5)), (0, 9, 70)
            ):
                line = command.replace("{}", "zqjxk"[:size])
                aliases = word_masks.masked_values(line.split() if argv else [])
                text = older + "\n" + line + "\n" + "x" * pad
                shown = check_results._scrubbed_tail(text, aliases)
                # The cut can fall inside a marker.
                kept = len(shown.partition("\n")[0].rpartition("D")[2])
                with self.subTest(command=command, size=size, pad=pad, argv=argv):
                    self.assertLessEqual(kept, limit - len(line) - pad - 2 - pushed[argv][at])

    def test_readers_keep_ordinary_words_beside_a_client_nothing_starts(self) -> None:
        for raw, word in ordinary_launchers():
            for surface, shown in render_text(raw, 4096).items():
                with self.subTest(raw=raw, surface=surface):
                    self.assertTrue(word in shown)

    def test_readers_keep_a_quoted_launcher_private_past_its_quote_in_command_words(self) -> None:
        # Words after a quoted launcher were already hidden here. Reading the
        # launcher in text must not take that away.
        _, value, parts = spelling("b00000")
        for start in ("env", "sudo -E", "%", "./"):
            raw = 'x "' + start + ' redis-cli usage" -a ' + value
            words = raw.replace("./ ", "./").split()
            with self.subTest(start=start):
                self.assertTrue(hidden(" ".join(word_masks.mask_words(words)), parts))
                shown = value_scrub.scrub_values(value, word_masks.masked_values(words))
                self.assertTrue(hidden(shown, parts))

    def test_readers_keep_an_unclosed_quoted_login_private_to_the_line_end(self) -> None:
        _, _, parts = spelling("b00000")
        for raw, echo in unclosed_examples():
            with self.subTest(raw=raw):
                self.check_command(raw, echo, parts, unfinished=True)

    def test_readers_can_echo_short_words_from_an_unclosed_quoted_login(self) -> None:
        _, value, parts = spelling("b00000")
        aliases = word_masks.masked_values(["redis-cli", "-a", "http river, " + value + ". done"])
        aliases += word_masks.masked_values(
            ('- env redis-cli -a"http river, ' + value + ".").split()
        )
        self.assertTrue(hidden(value_scrub.scrub_values(value, aliases), parts))
        self.assertTrue("river then" in value_scrub.scrub_values("river then", aliases))

    def test_readers_keep_words_after_a_quoted_login_in_brackets(self) -> None:
        _, value, parts = spelling("b00000")
        for start, flag, close in itertools.product(
            ("x && env redis-cli", "x && % ./redis-cli", "* uv run redis-cli --host=http"),
            (" -a ", " -a"),
            (")", "`"),
        ):
            raw = start + flag + '"river ' + value + ' stone"' + close + " history"
            for surface, shown in render(raw, "history").items():
                with self.subTest(raw=raw, surface=surface):
                    self.assertTrue(not any(part in shown for part in parts))
                    self.assertTrue("history" in shown)

    def test_readers_keep_words_after_an_empty_quoted_password(self) -> None:
        _, value, parts = spelling("b00000")
        for q in ("'", '"'):
            for shown in render_text("- mysql -p" + q * 2 + value + " history", 4096).values():
                self.assertTrue(hidden(shown, parts))
                self.assertTrue("history" in shown)

    def test_readers_keep_a_value_private_after_several_encoded_colours(self) -> None:
        _, _, parts = spelling("b00000")
        for raw, echo in colour_pair_examples():
            with self.subTest(raw=raw):
                self.check_command(raw, echo, parts)
        for escape, gap in itertools.product(("%1B", "&#27;"), ("\r\n", "\n")):
            raw = "--service-key" + escape + "[0m" + escape + "[39m" + gap + "Never deploy."
            for surface, shown in render(raw, "Never").items():
                with self.subTest(escape=escape, surface=surface):
                    self.assertTrue("Never" in shown)
        for flag in ("--service-key", "--token"):
            for surface, shown in render(flag + "%1B[0m %1B[39m Never deploy.", "Never").items():
                with self.subTest(flag=flag, surface=surface):
                    self.assertTrue("Never" in shown)

    def test_readers_can_echo_a_webhook_from_inside_any_closing_marks(self) -> None:
        _, _, parts = spelling("b00000")
        for raw, echo in webhook_examples():
            with self.subTest(raw=raw):
                self.check_command(raw, echo, parts)

    def test_readers_keep_a_login_private_after_a_search_with_more_operands(self) -> None:
        _, value, parts = spelling("b00000")
        for words in (
            ["grep", "redis-cli", "-a", "README.md", "redis-cli -a " + value],
            ["grep", "redis-cli", "-a", "README.md", "redis-cli", "-a", value],
            ["grep", "redis-cli", "-a", "README.md", "x", "redis-cli", "-a", value],
        ):
            call = shell_calls._ShellCall(1.0, "/w", {"command": shlex.join(words)})
            part = call.parts[0]
            for shown in (
                " ".join(word_masks.mask_words(words)),
                value_scrub.scrub_values(value, word_masks.masked_values(words)),
                shell_lexer._check_line(part.words, part.raw, results=call.redactions),
                check_results._scrubbed_tail(value, call.masked_values),
            ):
                with self.subTest(words=words):
                    self.assertTrue(hidden(shown, parts))

    def test_readers_get_each_client_named_host_checked_once(self) -> None:
        _, value, _ = spelling("b00000")
        original = logins._login_values
        for host, count in itertools.product(("-h http ", "--host=http "), (32, 64, 128)):
            sizes: list[int] = []

            def observe(words: list[str], sizes: list[int] = sizes) -> Iterator[tuple[int, int]]:
                sizes.append(len(words))
                return original(words)

            with patch.object(logins, "_login_values", observe):
                word_masks.masked_values(("cmd redis-cli " + host * count + "-a " + value).split())
            with self.subTest(host=host, count=count):
                # Measured at 604, 1,180 and 2,332 words: the output cutoff
                # reads the command once more. Rereading the chain from every
                # client grows with its square instead.
                self.assertLessEqual(sum(sizes), 19 * count + 16)

    def test_readers_keep_intermediate_values_private_and_public_neighbours_visible(self) -> None:
        check_command_boundaries()

    def test_readers_can_keep_examples_and_separate_settings(self) -> None:
        check_public_words()

    def test_readers_keep_both_echoes_private_after_a_short_option_or_reset(self) -> None:
        check_skipped_prefixes()

    def test_readers_keep_the_warning_on_the_next_line(self) -> None:
        check_warnings()

    def test_readers_keep_formatted_key_names_without_their_values(self) -> None:
        _, value, parts = spelling("b00000")
        for cue, gap in itertools.product(
            (
                "AccountKey=",
                "client-key-data: ",
                "AWS_SECRET_ACCESS_KEY=",
                "Ocp-Apim-Subscription-Key: ",
                "DB_PASS=",
                "DB_PASSWORD=",
                "PGPASSWORD=",
                "SecretAccessKey=",
            ),
            ("\u200b", "<wbr>", "&#8203;", "%E2%80%8B"),
        ):
            body = value.ljust(40, "x") if cue.startswith(("AWS", "SecretAccessKey")) else value
            with self.subTest(cue=cue, gap=gap):
                self.check_command(cue[:4] + gap + cue[4:] + body, body, parts)

    def test_readers_never_see_decoded_json_or_a_webhook_path_in_an_echo(self) -> None:
        _, value, parts = spelling("b00000")
        for escape in ('"', "\\"):
            body = escape.join(parts)
            doc = json.dumps({"password": body})
            for depth, text in enumerate((doc, json.dumps(doc))):
                with self.subTest(depth=depth, escape=escape):
                    self.check_command(text, body, parts)
        for route, punctuation in itertools.product(
            (
                "hooks.slack.com/SERVICES/T/B/",
                "discord.com/API/WEBHOOKS/123/",
                "discord.com/api/webhooks/123/",
            ),
            (".", ","),
        ):
            with self.subTest(route=route, punctuation=punctuation):
                self.check_command("https://" + route + value + punctuation, value, parts)

    def test_readers_keep_both_the_key_and_the_following_header_private(self) -> None:
        _, value, parts = spelling("b00000")
        for gap in (" ", "\n", "\r\n"):
            with self.subTest(gap=gap):
                self.check_command("X-Api-Key: Custom" + gap + value, value, parts)
                self.check_command("X-Api-Key: " + parts[0] + gap + value, value, parts)
                body = gap.join(parts)
                self.check_command(
                    "AccountKey=" + body + gap + "Authorization: Bearer " + "q" * 24, body, parts
                )

    def test_readers_can_paste_login_commands_inside_prose(self) -> None:
        _, value, parts = spelling("b00000")
        for lead, end in (
            ("- ", ""),
            ("* ", ""),
            ("run: ", ""),
            ("Try `", "`"),
            ("echo $(", ")"),
            ("sh -c '", "'"),
            ("It's safe to run ", ""),
            ("git log -p history\r\n", ""),
        ):
            for command in ("redis-cli -a ", "docker login -p ", "http -a reader:", "mysql -p"):
                with self.subTest(lead=lead, command=command):
                    self.check_command(lead + command + value + end, value, parts)
        for br in ("\n", "\r\n"):
            self.check_command("redis-cli \\" + br + " -a " + value, value, parts)
            self.check_command("redis-cli -a \\" + br + " " + value, value, parts)

    def test_readers_can_quote_or_encode_a_pasted_login(self) -> None:
        _, value, parts = spelling("b00000")
        for start in ("- redis-cli -a ", "run: redis-cli -a ", "echo $(redis-cli -a "):
            for q in ("'", '"'):
                body = " ".join(parts)
                self.check_command(start + q + body + q, body, parts)
        for gap in ("&#32;", "%20", "\u200b "):
            self.check_command("- redis-cli" + gap + "-a " + value, value, parts)

    def test_readers_keep_a_short_option_private_only_after_an_invisible_join(self) -> None:
        _, value, parts = spelling("b00000")
        for gap in ("\u200b", "\ufe0f", "\x00"):
            self.check_command("-p" + gap + "\x1b[0m " + value, value, parts)
        for shown in render("git log -p\x1b[0m history", "history").values():
            self.assertIn("history", shown)

    def test_readers_can_use_a_second_option_even_inside_a_rejected_operand(self) -> None:
        _, value, parts = spelling("b00000")
        for prefix in (
            "--service-key=\t",
            "--service-key=$ref/--client-secret=",
            "--auth=$ref/--service-key\0",
            '--client-secret="$ref --service-key=',
        ):
            with self.subTest(prefix=prefix):
                self.check_command(prefix + value, value, parts)

    def test_readers_keep_vendor_labels_private_even_with_a_source_suffix(self) -> None:
        check_labels()

    def test_readers_can_see_file_and_stdin_status_labels(self) -> None:
        for name in (
            "service-key",
            "private-key",
            "client-secret",
            "password",
            "access-token",
            "api-key",
        ):
            for ending in ("file", "stdin"):
                label = "Ops --" + name + "-" + ending
                self.assertEqual(tracker_statuses.status_word(label), label)
                self.assertNotEqual(
                    tracker_statuses.status_word(label + " --auth hidden"), label + " --auth hidden"
                )

    def test_readers_keep_every_joined_argument_private_after_shell_parsing(self) -> None:
        _, _, parts = spelling("b00000")
        body = " ".join(parts)
        for gap in ("\u200b", " , ", " = ", ",=", " ,=", "%2C", "&#44;", "\ufe0f"):
            for quote_char in ("'", '"'):
                with self.subTest(gap=gap, quote=quote_char):
                    # An unquoted ampersand would terminate the shell command.
                    join = shlex.quote(gap) if "&" in gap else gap
                    raw = "pytest --token" + join + quote_char + body + quote_char + " -q"
                    call = shell_calls._ShellCall(1.0, "/w", {"command": raw})
                    part = call.parts[0]
                    for shown in (
                        " ".join(word_masks.mask_words(list(part.raw))),
                        shell_lexer._check_line(part.words, part.raw, results=call.redactions),
                        check_results._scrubbed_tail(body, call.masked_values),
                    ):
                        self.assertTrue(hidden(shown, parts))

    def test_readers_can_mix_punctuation_formatting_and_separate_equals(self) -> None:
        _, value, parts = spelling("b00000")
        for gap in COMMAND_JOINS:
            with self.subTest(gap=gap):
                self.check_command("--service-key" + joined_operand(gap, value), value, parts)

    def test_readers_keep_an_unfinished_quote_private_to_the_line_boundary(self) -> None:
        _, _, parts = spelling("b00000")
        for flag, quote_char in itertools.product(
            ("--service-key ", "--token , ", "--token\ufe0f"), ("'", '"')
        ):
            with self.subTest(flag=flag, quote=quote_char):
                self.check_command(
                    flag + quote_char + " ".join(parts), " ".join(parts), parts, unfinished=True
                )

    def test_readers_can_echo_only_the_last_piece_of_an_encoded_value(self) -> None:
        _, value, parts = spelling("b00000")
        for leading, comma in itertools.product(("", "null"), ("%2C", "%252C", "&#44;")):
            with self.subTest(leading=leading, comma=comma):
                self.check_command("password%3D" + leading + comma + value, value, parts)

    def test_readers_keep_a_formatted_operand_private_beside_plain_examples(self) -> None:
        _, value, parts = spelling("b00000")
        self.check_command("--token, <b>" + value + "</b>", value, parts)
        for shown in render_text("Use --token, <b>example</b> here", 4096).values():
            self.assertIn("example", shown)

    def test_readers_keep_the_next_sentence_and_ordinary_formatting(self) -> None:
        for gap in (",\r\n", " ,\n", ", <b>example</b> "):
            for surface, shown in render_text("Use --service-key" + gap + "Done.", 4096).items():
                if surface != "direction":
                    self.assertIn("Done.", shown)

    def test_readers_can_double_line_end_and_header_scans(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        _, value, parts = spelling("b00000")
        for unit, tail in (
            ("--service-key 'word\n", "--service-key '" + value + "\nNever deploy."),
            ("AccountKey=example; ", "X-Api-Key: Custom " + value),
        ):
            elapsed = []
            for size in (100_000, 200_000):
                raw = unit * (size // len(unit)) + tail
                start = time.process_time()
                shown = (
                    redaction_prose.mask_prose(raw, direction=True)
                    if "\n" in unit
                    else check_results._scrubbed_tail(raw, [])
                )
                elapsed.append(time.process_time() - start)
                self.assertTrue(hidden(shown, parts))
            self.assertLess(elapsed[1], elapsed[0] * 3 + 0.1)

    def test_readers_can_double_the_size_of_a_pasted_command(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        _, value, parts = spelling("b00000")
        for unit in (
            "--auth=$x/",
            "Try `redis-cli -a example` ",
            "- redis-cli -h http -a 'example http tail' | ",
            "X-Api-Key: demo src/components/Header.tsx ",
            "Endpoint=https://example.org/a?lang=en;AccountKey=demo ",
            "AccountKey=demo more parts== Authorization: header ",
            "--service-key\u200b\x1b[39m demo ",
            'grep -e "Run redis-cli usage" -a README.md | ',
            "X-Api-Key: demo\r\n /v1/projects/metrics ",
            "Endpoint=https://example.org?x=example;AccountKey=demo ",
            "--token\u200b\x1b[0m\x1b[39m demo ",
            "Account<wbr>Key=example ",
            "--token ,= x ",
            "- docker exec -it c env A=b sudo -E redis-cli -a demo ",
            "- env - env - env x redis-cli -a demo ",
            "me@host:~/a/b/c$ ./bin/redis-cli -a demo ",
            "- redis-cli --host=http -a 'http demo ",
            '- redis-cli -h "http" -h http -a "http demo" ',
            '"http -a x" ',
            '- env redis-cli -a \'http \\\\"mysql -p"demo ',
            "--token%1B[1m%1B[39m demo ",
            "(https://hooks.slack.com/services/T/B/demo-route)]; ",
        ):
            times = []
            for size in (100_000, 200_000):
                raw = (unit * (size // len(unit))).ljust(size) + " --service-key ,= " + value
                start = time.process_time()
                shown = rows.redact_secrets(raw)
                aliases = word_masks.masked_values(raw.split())
                times.append(time.process_time() - start)
                self.assertTrue(hidden(shown, parts))
                self.assertTrue(hidden(value_scrub.scrub_values(value, aliases), parts))
                self.assertLess(sum(map(len, aliases)), 20 * len(raw))
            self.assertLess(times[1], times[0] * 3 + 0.1)


class RequestCorpus(unittest.TestCase):
    def check_private(self, raw: str, value: str, surfaces: str = "") -> None:
        shown = render_text(raw, 4096)
        for i, words in enumerate(([raw], raw.split())):
            shown[f"words{i}"] = " ".join(word_masks.mask_words(words))
            shown[f"echo{i}"] = value_scrub.scrub_values(
                "echo " + value, word_masks.masked_values(words)
            )
        for name in surfaces.split() or shown:
            with self.subTest(surface=name):
                self.assertFalse(
                    any(value[i : i + 6] in shown[name] for i in range(len(value) - 5))
                )

    def test_an_empty_header_cannot_take_the_following_label(self) -> None:
        _, value, _ = spelling("000000")
        for a, b, gap in itertools.product(
            ("api-key", "DD-API-KEY"), ("X-Api-Key", "api-key"), ("\n", " \r\n")
        ):
            self.check_private(
                a + ":" + gap + b + ": " + value,
                value,
                "page clip model direction output words0 echo0",
            )
            self.check_private('"' + a + '":' + gap + '"' + value + '"', value)

    def test_echo_knows_the_value_before_cookie_or_scalar_punctuation(self) -> None:
        _, value, _ = spelling("000000")
        for prefix, tail in itertools.product(
            ("Cookie: id=", "curl -b id=", "Set-Cookie: sid="),
            (",", ", then retry", ", https://example.org/x"),
        ):
            self.check_private(prefix + value + tail, value)
        for q in ("'", '"'):
            self.check_private("$(curl -b " + q + "id=" + value + q + ")", value)
            self.check_private("api-key: " + q + value + "; Path=/", value)

    def test_a_cut_header_cannot_erase_an_overlapping_dictionary_mask(self) -> None:
        _, value, _ = spelling("000000")
        other = "Magnolia" + str(88) + "Spruce" + str(31)
        for header in ("api-key", "X-Api-Key"):
            for field, prefix in (("Cookie", "id="), ("X-Api-Key", "")):
                mapping = f"""headers={{"X-Api-Key":'{value}',"{field}":'{prefix}{other}'}}"""
                words = [header + ": '", mapping]
                for part in (value, other):
                    self.assertFalse(part in " ".join(word_masks.mask_words(words)))

    def test_the_inner_assignment_remains_private(self) -> None:
        _, value, _ = spelling("000000")
        for q, field, close in itertools.product(
            ("'", '"'), ("APP_SALT", "APP_AUTH"), (True, False)
        ):
            self.check_private(
                "password="
                + q
                + ("hello, " if not close else "")
                + field
                + "="
                + value
                + (q if close else ""),
                value,
            )

    def test_wrapped_values_keep_their_original_prose_masks(self) -> None:
        _, value, _ = spelling("000000")
        for name in ("DB_PASS", "API_KEY", "password"):
            tail = ("Magnolia" + name.split("_")[0]).capitalize()
            self.check_private(
                name + "=" + value + "\n" + tail + " is the value", tail, "model direction"
            )
        sentence = "\nNext sentence follows."
        self.check_private(
            "<password>x<![CDATA[" + value + "]]></password>" + sentence, value, "model direction"
        )
        for prefix in ("f", "b"):
            self.check_private(
                "'Authorization': " + prefix + "'" + value + "'" + sentence, value, "direction"
            )

    def test_only_a_sentence_after_a_closed_value_escapes_the_join(self) -> None:
        _, value, _ = spelling("000000")
        for word, rest in (
            ("magnolia", " is next"),
            ("Magnolia3", " is next"),
            ("Magnolia", " Is next"),
            ("Magnolia", ""),
        ):
            for name in ("DB_PASS", "APP_AUTH"):
                raw = name + '="' + value + '"\n' + word + rest
                self.check_private(raw, word, "model direction")

    def test_opaque_fields_do_not_get_the_public_word_exception(self) -> None:
        _, value, _ = spelling("000000")
        other = "Willow" + str(42) + "Tulip" + str(83)
        for field in ("Endpoint=https://example.org/", "Region=", "AccountName="):
            for pair in (
                (field + value, "AccountKey=" + other),
                ("AccountKey=" + other, field + value),
            ):
                self.check_private(";".join(pair), value, "model direction words0 words1")
        for raw in (
            "headers={'X-Api-Key':'" + other + "','Accept':'" + value + "'}",
            "headers={'" + value + "':",
        ):
            self.check_private(raw, value, "model direction words0 words1")

    def check_public(self, raw: str, phrase: str, expected: str = "1111111111") -> None:
        shown = list(render_text(raw, 4096).values())
        echoes = []
        for words in ([raw], raw.split()):
            shown.append(" ".join(word_masks.mask_words(words)))
            echoes.append(
                value_scrub.scrub_values("echo " + phrase, word_masks.masked_values(words))
            )
        for i, (text, required) in enumerate(zip(shown + echoes, expected, strict=True)):
            if required == "1":
                with self.subTest(surface=i):
                    self.assertTrue(phrase in text)

    def test_readers_keep_the_instructions_between_delimiter_names(self) -> None:
        _, value, _ = spelling("000000")
        for kind, phrase in itertools.product(
            ("RSA ", "PGP ", ""),
            (
                "marks the start of the file.",
                "Review options before looking for",
                "is the opening delimiter and the closing delimiter is",
            ),
        ):
            end = "-" * 5 + "END " + kind + "PRIVATE KEY" + "-" * 5
            begin = end.replace("END", "BEGIN")
            raw = "Look for " + begin + " " + phrase + " " + end + " in the docs."
            self.check_public(raw, phrase)
            self.check_private(raw.replace(phrase, phrase + " Cookie: id=" + value), value)

    def test_delimiter_mentions_do_not_hide_adjacent_instructions(self) -> None:
        end = "-" * 5 + "END PRIVATE KEY" + "-" * 5
        begin = end.replace("END", "BEGIN")
        _, value, _ = spelling("000000")
        for verb in ("Use", "Send", "Output", "Verify", "finish with"):
            self.check_public("Start.\n" + verb + " " + end + " to close the block.", verb)
        for word in ("marker", "delimiter"):
            self.check_public("Search for " + begin + " " + word, word)
        for sentence in ("2026 was busy.", "HTTP2 supported.", "2026 results."):
            for block in (begin + "\n", "client-key-data: |\r\n  "):
                self.check_public(block + value + "\n" + sentence, sentence)

    def test_a_cut_cookie_does_not_consume_a_following_sentence(self) -> None:
        _, value, _ = spelling("000000")
        for q, gap, sentence in itertools.product(
            ("'", '"'),
            ("\n", "\r\n"),
            (
                "Done.",
                "Next, try again.",
                "Retry in 5 minutes.",
                "Check the URL.",
                "See https://example.org/guide for help.",
                "Please retry after the update has finished running on the server.",
            ),
        ):
            raw = "Cookie: id=" + q + value + gap + sentence
            self.check_public(raw, sentence)
            self.check_private(raw, value)

    def test_readers_keep_the_command_after_a_cookie_argument(self) -> None:
        _, value, _ = spelling("000000")
        for op, q in itertools.product(("&&", ";", "&", "|"), ("'", '"')):
            raw = "curl -b " + q + "id=" + value + q + op + " git switch -b topic=release"
            self.check_public(raw, "release", "1110011000")
            self.check_private(raw, value)

    def test_a_new_paragraph_ends_a_header_example(self) -> None:
        for gap, phrase in itertools.product(
            ("\n", "\r\n\r\n"), ("Documentation follows.", "description:", "- first")
        ):
            self.check_public("See X-Api-Key:" + gap + phrase, phrase, "1101011000")

    def test_later_cookie_components_stay_private(self) -> None:
        _, value, _ = spelling("000000")
        other = "Camellia" + str(18) + "Holly" + str(52)
        for gap in (", ", ",\t", "'; ", "' ; "):
            raw = "Cookie: a=" + other + gap + ("id=" if ";" in gap else "") + value + "; n=1"
            for part in (value, other):
                self.check_private(raw, part)

    def test_curl_options_survive_quoted_or_escaped_separators(self) -> None:
        _, value, _ = spelling("000000")
        for option in (
            "-b 'jar.txt' -H 'Accept: a; b'",
            r"https://example.org/?a\&b",
            r"""-H "X: a \"b; c\" d" """,
            r"""-H 'X: it'\''s; y' """,
            "-d '{\n  \"a\": 1\n}'",
        ):
            for flag in ("-b", "--cookie"):
                self.check_private("curl " + option + " " + flag + " 'id=" + value + "'", value)

    def test_readers_cannot_see_later_cookie_dictionary_entries(self) -> None:
        _, value, _ = spelling("000000")
        for prior in ({"theme": None}, {"nested": {"k": 1}}, {"my key": "x"}, {"a:b": "x"}):
            self.check_private(json.dumps({"cookies": {**prior, "sid": value}}), value)
        self.check_private(
            json.dumps({"cookies": [{"name": "sid", "value": value, "domain": "example.org"}]}),
            value,
        )

    def test_readers_cannot_see_a_short_key_tail_or_body_after_a_long_comment(self) -> None:
        _, value, _ = spelling("000000")
        begin = "-" * 5 + "BEGIN PRIVATE KEY" + "-" * 5
        for gap in ("\n", "\r\n", r"\n", " "):
            for tail in ("JuniperBirch", "elmwillow"):
                raw = gap.join((begin, value, tail)) + "\nNext sentence follows."
                self.check_private(raw, tail)
                self.check_public(raw, "Next sentence follows.")
            self.check_private(
                gap.join((begin, "Comment: Internationalisation test key", value)), value
            )


class ReaderJoins(unittest.TestCase):
    def test_output_keeps_the_original_cut_for_headers_logins_and_echoes(self) -> None:
        check_output_windows()

    def test_tail_does_not_reveal_an_earlier_word_after_a_long_mask_shrinks(self) -> None:
        _, plant, parts = spelling("b00000")
        for join, size in itertools.product(("\ufe0f", ", ", "\u3164"), (181, 520, 720)):
            raw = plant + " --token" + join + "x" * size + " done"
            for values in ([], ["unused"], ["done"]):
                shown = check_results._scrubbed_tail(raw, values)
                self.assertTrue(hidden(shown, parts))

    def test_request_cache_respects_boundaries_policies_and_returned_copies(self) -> None:
        _, plant, parts = spelling("b00000")
        split = ["pytest", "-p", "no:demo"]
        joined = ["pytest -p", "no:demo"]
        expanded = ["cmd", "--client-secret", plant]
        edge = "-" * 5
        label = "PGP " + "PRIVATE KEY BLOCK"
        armour = [
            "cmd",
            edge + "BEGIN",
            *(label + edge).split(),
            "Version:",
            "Demo",
            plant,
            parts[1],
            edge + "END",
            *(label + edge).split(),
        ]
        for reverse in (False, True):
            for words, other in (
                (split, joined),
                (split, split),
                (expanded, expanded),
                (armour, armour),
            ):
                results = recognition.Redactions()
                for alternate in (reverse, not reverse, reverse):
                    argv = other if alternate else words
                    if words == armour and alternate:
                        self.assertTrue(
                            word_masks.masked_values(argv, results=results)
                            == word_masks.masked_values(argv)
                        )
                        continue
                    pytest = words == other == split and alternate
                    full = words != expanded or alternate
                    shown = word_masks.mask_words(
                        argv, results=results, pytest=pytest, expanded=full
                    )
                    self.assertTrue(
                        shown == word_masks.mask_words(argv, pytest=pytest, expanded=full)
                    )
                    if words == expanded:
                        raw = " ".join(argv)
                        row = rows.safe_text(raw, 4096, results=results, expanded=full)
                        self.assertEqual(plant in row, not full)
                        shown.clear()
                        self.assertEqual(
                            len(word_masks.mask_words(argv, results=results, expanded=full)),
                            len(argv),
                        )

    def test_parsed_call_shares_the_recognition_with_its_title(self) -> None:
        _, plant, parts = spelling("b00000")
        raw = "pytest --token\ufe0f" + plant
        with (
            patch.object(recognition, "_recognize", wraps=recognition._recognize) as scan,
            patch.object(word_masks, "_recognize", scan),
        ):
            call = shell_calls._ShellCall(1.0, "/w", {"command": raw})
            part = call.parts[0]
            title = shell_lexer._check_line(part.words, part.raw, results=call.redactions)
            self.assertTrue(hidden(title, parts))
            self.assertEqual(sum(c.args[0] == raw for c in scan.call_args_list), 1)

    def test_collapsed_joins_leave_no_partial_stem(self) -> None:
        _, plant, parts = spelling("b00000")
        for gap, tag in itertools.product(
            ("\u200b" * 5, "\u200b" * 20, "\0" * 5),
            (" <header> ", " <b> ", " <i> <b> ", ' <span class="a"> '),
        ):
            raw = "Use --token" + gap + tag + plant + " end."
            self.assertTrue(hidden(redaction_prose.mask_prose(raw), parts))

    def test_both_joined_operands_survive_cursor_advancement_privately(self) -> None:
        _, _, (a, b, _) = spelling("b00000")
        for gap, sep in itertools.product(
            ("\ufe0f", " , ", "\u3164"), (" ", "\r\n", " && sudo env X=1 cmd ")
        ):
            raw = "cmd --token" + gap + a + sep + "--secret" + gap + b
            for shown in render(raw, a + " " + b).values():
                self.assertTrue(hidden(shown, (a, b)))

    def test_each_nested_operand_can_be_echoed_alone(self) -> None:
        _, _, (a, b, c) = spelling("b00000")
        for first, comma in itertools.product(("", "null", a), ("%2C", "%252C")):
            for n in (4, 64, 128):
                bodies = [first + comma + b + str(i) for i in range(n)]
                raw = "pytest " + comma.join("password%3D" + body for body in bodies)
                aliases = word_masks.masked_values(raw.split())
                self.assertLess(sum(map(len, aliases)), len(raw) * 20)
                for body in bodies:
                    for echo in (body, body.replace(comma, ",")):
                        self.assertTrue(hidden(check_results._scrubbed_tail(echo, aliases), (b,)))
        for join, sep, quote_char in (("\0", "/", ""), (",", ",", ""), ("\u200b", ",", '"')):
            raw = "cmd --token" + join + quote_char + a + sep + "--password" + join + c + quote_char
            aliases = word_masks.masked_values(raw.split())
            for part in (a, c):
                self.assertTrue(hidden(value_scrub.scrub_values(part, aliases), (part,)))

    def test_unwrapped_bracket_echo_is_independent_of_tag_skipping(self) -> None:
        _, plant, parts = spelling("b00000")
        for prefix, body in itertools.product(
            ("-p = ", "--token , ", "--token\u200b"), (plant, "123" + plant, plant + "!")
        ):
            raw = "cmd " + prefix + "<" + body + ">;"
            for shown in render(raw, body).values():
                self.assertTrue(hidden(shown, parts))

    def test_examples_and_connectives_keep_their_surface_specific_visibility(self) -> None:
        def visibility(raw: str, word: str) -> str:
            shown = list(render(raw, word).values())
            words = raw.split()
            shown.extend(
                (
                    shell_lexer._command_line(words),
                    shell_lexer._check_line(words),
                    check_results._scrubbed_tail(word, word_masks.masked_values(words)),
                )
            )
            return "".join(str(int(word in text)) for text in shown)

        for tag in ("<your-token>", "<your_token>", "<token>"):
            self.assertEqual(
                visibility("Use --token\u200b " + tag + " here", "here"), "00011011111"
            )
        for example in ("<your-token>", "<b>example</b>"):
            raw = "Use --token, " + example + " here"
            for shown in list(render(raw, "here").values())[:7]:
                self.assertTrue(
                    example in shown and "here" in shown and patterns.SECRET_MARKER not in shown
                )
        self.assertEqual(
            visibility("Use --token = <your-token> here", "<your-token>"), "00000011111"
        )
        for join, bit in ((", ", "1"), (" , ", "0"), (" , = ", "1")):
            self.assertEqual(visibility("Use --token" + join + "then say done", "then"), bit * 11)
            self.private("--token" + join)

    def test_flag_lists_leave_ordinary_words_readable(self) -> None:
        for line, count in (
            ("Use --auth, --cookie, or neither", 0),
            ("pass --token, --verbose and --json to it", 0),
            ("The flags --token, --password and --secret are masked", 2),
            ("It reads --token, then --config, then the file", 0),
        ):
            for shown in (rows.redact_secrets(line), direction_review(line, 4096)[0]):
                self.assertEqual(shown.count(patterns.SECRET_MARKER), count)

    def test_shortening_a_direction_cannot_publish_its_clipped_suffix(self) -> None:
        _, plant, _ = spelling("b00000")
        for n in (511, 513):
            raw = (
                "x\u200cy --to\u200bken\v%22="
                + "word " * n
                + plant
                + "\\u0022"
                + plant
                + ";See: --secret\x1b[31m--password\f%27\U000e0020 "
                + plant
                + "\u200b"
            )
            text, clipped, _ = direction_review(raw, 4096)
            self.assertFalse(plant in text)
            self.assertTrue(clipped)

    def test_direction_keeps_both_cleanups_of_the_collapsed_words(self) -> None:
        _, plant, parts = spelling("b00000")
        wide = "".join(chr(ord(c) + 0xFEE0) for c in "--token")
        for flag, tag, n in itertools.product(
            (wide, "--to&#107;en", "--to%6Ben"), ("<b>", "<!-- x -->"), (505, 511, 512, 513, 520)
        ):
            raw = "Use " + flag + tag + " " + "z" * n + plant + " now"
            for shown in (
                redaction_prose.mask_prose(raw, direction=True),
                direction_review(raw, 4096)[0],
            ):
                self.assertTrue(hidden(shown, parts), n)
        for comma in ("%2C", "%252C"):
            raw = "cmd --api-key<b>\x85a1" + comma + " " + plant
            for shown in (
                redaction_prose.mask_prose(raw, direction=True),
                direction_review(raw, 4096)[0],
            ):
                self.assertTrue(hidden(shown, parts))

    def test_output_retains_the_independent_command_scrub(self) -> None:
        _, plant, parts = spelling("b00000")
        label = "Authorization:"
        call = shell_calls._ShellCall(1.0, "/w", {"command": "pytest --password " + label})
        for tag, padding in itertools.product(("<b>", "<!-- x -->"), (0, 179, 180, 181)):
            raw = (
                "x" * padding + " Use --token\ufe0f" + tag + " " + label + "\r\n" + plant + " times"
            )
            for values in ([label], call.masked_values, [label, label[:-1], plant[:6]]):
                self.assertTrue(hidden(check_results._scrubbed_tail(raw, values), parts))

    def test_output_keeps_fragments_private_when_command_aliases_change(self) -> None:
        # Each template varies the command-derived aliases as well as the scrubbed line.
        templates = (
            '\n--to\u200bken<span class="a">\v{0}&#59;{1}\u200b https://user: {2}\r\nnext line',
            "Use --secret%22{0}%252C{1}<b>{2},sshpass --TOKEN<a href='q'>\r\n\u2060%2C{3}<b>{4}&b=csudo cmd Authorization: Bearer \0=/<br/>{5}&#59;{6})",
            '; Authorization:Bearer\n\\"\r\n{0} | catx\u200cy --t<b>ok</b>en\x1b--to\u200bken=\r{1}\x1b[0m{2} && ls -la',
            "curl https://user:{0}'{1}<b>{2})curl --to\u200bken\x85<b> {3},{4}\u200bcmd pass%77ord=\ufeff--api-key={5}%27{6}</b>",
            ", --cookie\r{0}'{1}!grep X-Api-Key: <a href='q'>{2} done, password%3D\u200b--token\x07<!-- x --><span class=\"a\"></b>{3}\\u0022{4},{5} done",
            ", --TOKEN</b>\ufeff\ufeff\r\n"
            + "a" * 513
            + "{0}%2C{1} {2}!cmd --TOKEN --api-key{3}'{4}%252C{5};",
            'sudo cmd Set-Cookie: sid=<b> <span class="a">{0} done --t<b>ok</b>en=\t{1} {2}"{3} done',
        )
        for i, template in enumerate(templates):
            rng = random.Random(i)
            fragments = ["".join(rng.choices("bcdfghjkmnpqrstvwxz", k=10)) for _ in range(7)]
            if i == 6:
                fragments[0] = fragments[0][:6].title() + str(42)
                fragments[1] = fragments[1][:9] + str(8)
                fragments[2] = "".join(rng.choices("0123456789abcdef", k=32))
                fragments[3] = fragments[3][:6] + str(5)
            raw = template.format(*fragments)
            try:
                words = shlex.split(raw)
            except ValueError:
                words = raw.split()
            values = word_masks.masked_values(words)
            tail = check_results._scrubbed_tail(raw, values)
            self.assertTrue(hidden(tail, tuple(fragments)), i)

    def test_published_titles_keep_the_joined_cue(self) -> None:
        _, plant, parts = spelling("b00000")
        wide = "".join(chr(ord(c) + 0xFEE0) for c in "--token")
        cues = (
            "-p = Authorization:",
            "--token\ufe0fAuthorization:",
            "--token,--password",
            "--token,--secret,--password",
            "--token,password=",
            "--token\U000e0020--secret",
            "'--to\u200bken<b>'",
            "--to\u200bken\\<b\\>",
            wide + "\u200c--password",
            "'--to%6Ben<b>'",
        )
        for launch, cue, size in itertools.product(
            ("pytest", "env pytest", "sudo pytest"), cues, (0, 511, 512, 513, 520)
        ):
            raw = " ".join((launch, cue, "x" * size + plant))
            call = shell_calls._ShellCall(1.0, "/w", {"command": raw})
            part = call.parts[0]
            for publish in (shell_lexer._check_line, shell_lexer._command_line):
                title = publish(part.words, part.raw, results=call.redactions)
                for shown in (title, rows.redact_secrets(title)):
                    self.assertTrue(hidden(shown, parts), (launch, cues.index(cue), size))

    def private(self, prefix: str, suffix: str = "", *, value: str = "") -> None:
        _, plant, parts = spelling("b00000")
        raw = "cmd " + prefix + (value or plant) + suffix
        for surface, shown in render(
            raw, (value or plant) + (suffix if suffix == ".log" else "")
        ).items():
            with self.subTest(surface=surface):
                self.assertTrue(hidden(shown, parts))
        words = raw.split()
        self.assertFalse(any(part in shell_lexer._command_line(words) for part in parts))

    def test_a_reader_keeps_joined_words_beside_invisible_flag_joins(self) -> None:
        neighbour = "👩\u200d💻 x\u200cy"
        for point in (
            0xFE00,
            0xFE0F,
            0xE0100,
            0xE01EF,
            0xE0020,
            0xE007F,
            0x115F,
            0x1160,
            0x3164,
            0xFFA0,
        ):
            for flag in ("--token", "-p"):
                with self.subTest(point=point, short=len(flag) == 2):
                    self.private(neighbour + " " + flag + chr(point))
                    _, plant, _ = spelling("b00000")
                    raw = neighbour + " " + flag + chr(point) + plant
                    self.assertTrue(rows.redact_secrets(raw).startswith(neighbour))
                    cut = rows.redact_secrets(raw).index(patterns.SECRET_MARKER) + 1
                    self.assertTrue(rows.redact_clip(raw, cut).endswith(patterns.SECRET_MARKER))

    def test_a_reader_can_mix_breaks_controls_and_separate_arguments(self) -> None:
        for i, join in enumerate(
            (
                "-p\t=\n",
                "--token\0 =",
                "-p\u200c\t=",
                "-p\t=\u200b",
                "--token = ",
                "--token , ",
                "--token=\t",
                "--token , = , ",
                "--token $ref --password=\t",
            )
        ):
            with self.subTest(join=i):
                self.private(join)

    def test_a_reader_keeps_an_ordinary_git_option_and_its_operand(self) -> None:
        for i, gap in enumerate((" ", "\t", "\n", "\r\n", "\x1b[0m ", "\x1b[0m")):
            with self.subTest(gap=i):
                raw = "git log -p" + gap + "history"
                self.assertFalse(lexer._lex(view._cue_view(raw), []))
                # The older word pass always masks a plain -p operand,
                # even for git. Keep every previously readable surface.
                if gap.endswith("m "):
                    self.readable(raw, "history")
                elif not gap.endswith("m"):
                    for name, shown in render_text(raw, 4096).items():
                        if name not in ("model", "direction"):
                            self.assertTrue("history" in shown)
                else:
                    self.assertTrue(
                        "history"
                        in value_scrub.scrub_values(
                            "history", word_masks.masked_values(raw.split())
                        )
                    )

    def readable(self, raw: str, needle: str) -> None:
        words = raw.split()
        for i, shown in enumerate(
            (
                *render_text(raw, 4096).values(),
                " ".join(word_masks.mask_words(words)),
                shell_lexer._command_line(words),
                value_scrub.scrub_values("echo " + needle, word_masks.masked_values(words)),
            )
        ):
            with self.subTest(index=i):
                self.assertTrue(needle in shown)

    def test_a_reader_can_search_for_a_header_and_still_hide_a_real_header(self) -> None:
        self.readable("grep 'Authorization:' access.log", "access.log")
        # Even in a search, a scheme and operand still meet the base
        # header rule. Do not create a filename exemption.
        raw = "grep Authorization: Bearer access.log"
        self.assertFalse(lexer._lex(view._cue_view(raw), []))
        self.assertTrue(
            all("access.log" not in shown for shown in render(raw, "access.log").values())
        )
        self.private("Authorization: Bearer ", ".log")
        self.private("grep Authorization: Bearer ", ".log")

    def test_a_reader_can_use_spaced_tags_and_keep_the_word_after_a_placeholder(self) -> None:
        for i, tag in enumerate(
            (
                " <header> ",
                ",<header> ",
                '<span class="a"> ',
                "<!-- x --> ",
                "<b > ",
                "<b><i> ",
                "<b> <i> ",
            )
        ):
            with self.subTest(tag=i):
                self.private("--token\u200c" + tag)
        self.readable("Use --token <your-token> here", "here")
        raw = "Use --token\u200b <your-token> here"
        for name in ("model", "direction", "words", "echo"):
            self.assertTrue("here" in render(raw, "here")[name])

    def test_a_reader_can_quote_several_words_or_punctuate_a_bracketed_argument(self) -> None:
        _, _, parts = spelling("b00000")
        body = " ".join(parts)
        self.private("--token\u200b<", ">;")
        for delimiter in ("'", '"'):
            raw = "cmd --token\u200b" + delimiter + body + delimiter
            for words in (raw.split(), ["cmd", raw[4:]]):
                self.assertTrue(hidden(" ".join(word_masks.mask_words(words)), parts))
                for echo in (*parts, body):
                    self.assertTrue(
                        hidden(
                            value_scrub.scrub_values(echo, word_masks.masked_values(words)), parts
                        )
                    )
            for shown in render_text(raw, 4096).values():
                self.assertTrue(hidden(shown, parts))

    def test_a_reader_keeps_the_last_nested_flag_and_long_comma_tail_private(self) -> None:
        for n in (511, 512, 513, 2048):
            _, plant, _ = spelling("b00000")
            self.private("--password ,", value="a" * n + plant)
            for i, prefix in enumerate(
                (
                    "--token\0" + "," * n + "/--token\0",
                    "--token\0," + "a" * n + "/--token\0",
                    "--token ,/--token\0" + "a" * n + "/--token\0",
                )
            ):
                with self.subTest(length=n, form=i):
                    self.private(prefix)

    def test_a_reader_keeps_empty_and_null_pieces_and_inner_quotes_private(self) -> None:
        _, plant, parts = spelling("b00000")
        for leading in ("", "null", parts[0], plant):
            for delimiter in ("", '"'):
                for gap in ("%252C", "%27"):
                    body = leading + gap + plant
                    with self.subTest(
                        first=len(leading), outer=bool(delimiter), comma=len(gap) == 5
                    ):
                        for echo in (body, leading + ("," if len(gap) == 5 else "'") + plant):
                            for name, shown in render(
                                "Before. password%3D" + delimiter + body + delimiter + " Done.",
                                echo,
                            ).items():
                                with self.subTest(surface=name):
                                    self.assertTrue(hidden(shown, parts))
                                    if name != "echo":
                                        self.assertTrue("Done." in shown)

    def test_a_reader_can_echo_each_compound_operand_sharing_one_end(self) -> None:
        _, _, (a, b, c) = spelling("b00000")
        cue = "password%3D"
        for gap in (" ", "%252C"):
            body = a + "%252C" + b
            raw = cue + c + gap + cue + body
            words = ["cmd", raw]
            values = word_masks.masked_values(words)
            for shown in (
                rows.redact_secrets(raw),
                " ".join(word_masks.mask_words(words)),
                value_scrub.scrub_values(body, values),
                value_scrub.scrub_values(a + "," + b, values),
            ):
                self.assertTrue(hidden(shown, (a, b)))

        # A middle value must end before the following cue, even if
        # the decoded comma also belongs to the enclosing operand.
        gap = "%252C"
        bodies = [gap.join((a + str(i), b + str(i))) for i in range(4)]
        values = word_masks.masked_values(["cmd", gap.join(cue + body for body in bodies)])
        for body in bodies:
            for echo in (body, body.replace(gap, ",")):
                self.assertTrue(hidden(value_scrub.scrub_values(echo, values), (a, b)))

    def test_a_reader_gets_equal_masks_after_wide_and_plain_flags(self) -> None:
        flag = "--token"
        for name in (flag, "".join(chr(ord(c) + 0xFEE0) for c in flag)):
            for join in (" ", "\u200b"):
                self.private(name + join)

    def test_a_reader_can_double_nested_commands_without_copying_each_suffix(self) -> None:
        _, plant, parts = spelling("b00000")
        for unit in (",", '<b title="a"> ', "/--token\0", '"x" --token\0'):
            elapsed = []
            for n in (128, 256):
                raw = "cmd --token\0" + unit * n + plant
                start = time.process_time()
                values = word_masks.masked_values(raw.split())
                self.assertTrue(hidden(rows.redact_secrets(raw), parts))
                self.assertTrue(hidden(value_scrub.scrub_values(plant, values), parts))
                elapsed.append(time.process_time() - start)
                self.assertLess(sum(map(len, values)), 20 * len(raw))
            self.assertLess(elapsed[1], 3 * elapsed[0] + 0.1)

    def test_a_reader_can_split_words_after_an_earlier_rejected_option(self) -> None:
        self.private("--token=$ref/--password\0")
        self.private("--token=\t")
        self.private('--token\u200b"first ', '"')

    def test_a_reader_gets_one_recognition_per_input_across_surfaces(self) -> None:
        _, plant, parts = spelling("b00000")
        raw = "cmd --token\u200b" + plant
        words = raw.split()
        with (
            patch.object(recognition, "_recognize", wraps=recognition._recognize) as scan,
            patch.object(word_masks, "_recognize", scan),
        ):
            result = recognition.Redactions()
            for shown in (
                rows.redact_secrets(raw, results=result),
                rows.redact_clip(raw, 4096, results=result),
                rows.safe_text(raw, 4096, results=result),
                redaction_prose.mask_prose(raw, results=result),
                direction_review(raw, 4096, results=result)[0],
                output.redact_output(raw, raw, results=result),
                " ".join(word_masks.mask_words(words, results=result)),
                value_scrub.scrub_values(plant, word_masks.masked_values(words, results=result)),
                shell_lexer._command_line(words, results=result),
            ):
                self.assertTrue(hidden(shown, parts))
            counts = Counter(call.args[0] for call in scan.call_args_list)
            self.assertEqual(counts[raw], 1)
            self.assertEqual(max(counts.values()), 1)


class LongTaggedMessages(unittest.TestCase):
    def test_an_initial_mask_can_push_a_wrapped_value_over_the_threshold(self) -> None:
        _, _, parts = spelling("b00000")
        for tag in ("<b>", "<i>"):
            line = "Opening. " + tag + " password=" + "\r\n\t".join(parts) + " Next sentence."
            text = line.ljust(16384)
            for shown in (redaction_prose.mask_prose(text), direction_review(text, 4096)[0]):
                self.assertTrue(shown == patterns.SECRET_MARKER)
            for shown in render_text(text + " ", len(text) * 2).values():
                self.assertTrue(not any(p[:5] in shown for p in parts))

    def test_repeated_role_candidates_and_unresolved_labels(self) -> None:
        _, value, _ = spelling("b00000")
        for boundary, role in itertools.product(
            ("<!>", "<td>", "<!--x-->", "<div>", "->"), ("sort", "rt", "")
        ):
            self.refused(boundary + role + "_key=" + value)
        for cue, sep in itertools.product(
            ("cred", "login", "recovery code", "hash", "nonce", "webhook"), ("=", " is ")
        ):
            self.refused(cue + sep + value)

    def test_long_messages_with_single_and_unresolved_operands(self) -> None:
        _, value, parts = spelling("b00000")
        for cue in ("DBPASS=", "dbpass ", "pw: ", "access code: ", "password=", "<b>password</b> "):
            self.readable("<b>Ready</b> " + cue + value, parts)
        a, b = parts[0], "".join(parts[1:])
        uncertain = [
            "| password | " + value + " |",
            "<td>password</td><td>" + value + "</td>",
            "passwords: " + a + ", " + b,
            'password="' + a + "\n" + b + '"',
            "password: \u201c" + a + " " + b + "\u201d",
            "**password** - " + value,
            '"password": {"value": "' + value + '"}',
            "Cookie: <a href='/reset/" + value + "'>sid</a>=ok",
            "password=" + a + "\n" + "violet" + "harbor",
            "password=" + a + " and " + b,
        ]
        for cue, link in itertools.product(
            ("password", "pass<b>word"),
            (" is now ", " set to ", " was changed to ", " (prod): ", "\n- ", " \u2014 "),
        ):
            uncertain.append(cue + link + value)
        for line in uncertain:
            self.refused(line)
            self.refused("password=" + value + " Done. " + line)

    def test_indented_digits_belong_to_the_value(self) -> None:
        _, _, parts = spelling("b00000")
        for br, indent in itertools.product(("\r\n", "\\\n"), ("", " ", "  ", "\t")):
            self.readable("<b>Ready</b> password=" + (br + indent).join(parts), parts)
        self.readable("<b>Ready</b> password=" + "\r\n ".join(parts) + "\n", parts)

    def test_formatted_labels_and_encoded_operands(self) -> None:
        _, value, parts = spelling("b00000")
        for emphasis, gap in itertools.product(("**", "__", "`"), (": ", " = ")):
            self.readable(
                "<b>Ready</b> " + emphasis + "password" + emphasis + gap + "`" + value + "`", parts
            )
        for line in (
            "**password**: " + value,
            "password &rarr; " + value,
            "session_id=" + value,
            "PGPASSWORD " + value,
            "PGPASSWORD is " + value,
            "PGPASSWORD=" + value,
        ):
            self.readable("<b>Ready</b> " + line, parts)
            self.readable('<a title="' + line + '">Ready</a>', parts)
        for escape in ("&gt;", "&#62;", "%3E", "&lt;", "&quot;"):
            line = "password=" + escape.join(parts)
            self.readable("<b>Ready</b> " + line, parts)
            self.readable('<a title="' + line + '">Ready</a>', parts)

    def test_competing_header_masks_keep_both_values_private(self) -> None:
        _, value, parts = spelling("b00000")
        second = ("Map" + "leStone", "Oak" + str(98127))
        operand = "".join(second)
        title = "<b title='" + value + "'>"
        for line in (
            "Authorization<!-- " + value + " -->: Bearer " + operand,
            "Authorization" + title + ":</b> Bearer " + operand,
            "Authorization: " + title + "Bearer</b> " + operand,
        ):
            self.readable(line, parts + second)
        for scheme in ("Bearer", "Basic", "Digest"):
            body = 'username="bob", response="' + operand + '"' if scheme == "Digest" else operand
            self.readable(
                "Authorization: <a href='/reset/" + value + "'>" + scheme + "</a> " + body,
                parts + second,
            )

    def refused(self, line: str) -> None:
        sentence = "Opening. <b>Ready</b> " + line + " Next sentence."
        text = sentence + " " * (16385 - 2 * len(sentence)) + sentence
        for name, shown in render_text(text, len(text) * 2).items():
            with self.subTest(surface=name):
                self.assertTrue(shown == patterns.SECRET_MARKER)

    def test_unfinished_attributes_and_plain_mentions(self) -> None:
        _, value, parts = spelling("b00000")
        for tag, gap in itertools.product(("<a ", "<code "), (" ", " disabled ")):
            for attr in ("title=", "data-value = ", 'title="'):
                self.refused(tag + attr + value + gap + "<i>ready</i>")
            self.refused(tag + "<i>ready</i>")
            self.readable(tag + "mentioned here. password " + value, parts)
        table = "<b>Ready</b>" + "<tr><td>name</td></tr>" * 900
        self.assertTrue(rows.redact_secrets(table) == table)

    def readable(self, line: str, parts: tuple[str, ...]) -> None:
        text = "Opening. " + line + " Next sentence. " + "ordinary words " * 1100
        text += "Opening. " + line + " Next sentence."
        for name, shown in render_text(text, len(text) * 2).items():
            with self.subTest(surface=name):
                self.assertTrue(hidden(shown, parts))
                self.assertTrue("Opening." in shown and "Next sentence." in shown)

    def test_a_reader_keeps_the_sentence_beside_a_value_on_either_side_or_inside_a_tag(
        self,
    ) -> None:
        _, value, parts = spelling("b00000")
        for line in (
            "password=" + value + " <i>ready</i>",
            "<b>password=" + value + "</b>",
            "<code>ready</code> password=" + value,
            '<a title="password ' + value + '">ready</a>',
            "<a href='/guide'>ready</a> password is " + value,
            "<code password=" + value + ">",
        ):
            self.readable(line, parts)

    def test_a_reader_can_split_a_cue_and_its_value_across_nested_or_encoded_tags(self) -> None:
        _, _, parts = spelling("b00000")
        for tag in (r"\<b>", "<b><i></i></b>", r"\u003cb\u003e", "&lt;b&gt;", "<b>\u200b"):
            self.readable("pass" + tag + "word=" + tag.join(parts), parts)

    def test_a_reader_keeps_the_tail_after_a_tag_at_each_old_window_edge(self) -> None:
        _, value, parts = spelling("b00000")
        for edge in (16383, 16384, 16385):
            prefix = "Opening. ".ljust(edge - 2) + "pa<b>ssword="
            text = prefix + value + " Next sentence."
            for shown in (
                rows.redact_secrets(text),
                rows.safe_text(text, len(text)),
                redaction_prose.mask_prose(text),
            ):
                self.assertTrue(hidden(shown, parts))
                self.assertTrue(shown.startswith("Opening.") and shown.endswith(" Next sentence."))
            self.assertTrue(hidden(rows.redact_clip(text, len(prefix) + 5), parts))

    def test_a_reader_can_mention_an_unclosed_tag_and_break_before_a_value(self) -> None:
        _, value, parts = spelling("b00000")
        for gap in ("\r\n", "\u200b", "\u2060"):
            self.readable("<a mentioned here. password" + gap + value, parts)

    def test_a_reader_can_read_ordinary_sentences_beside_a_linked_or_wrapped_value(self) -> None:
        _, value, parts = spelling("b00000")
        for line in (
            "password is: " + value,
            "login_key_id " + value,
            "password=" + "\r\n".join(parts),
        ):
            self.readable("<b>Ready.</b> " + line, parts)
        text = "<i>Compass is ready.</i> The session is working. " + "ordinary words " * 1100
        self.assertTrue(rows.redact_secrets(text) == text)

    def test_a_reader_can_open_many_tagged_sentences_promptly(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        _, value, parts = spelling("b00000")
        unit = "<b>Ready</b> <i>now</i>. "
        tail = " pass<code>word=" + value + " Done."
        for clean in (rows.redact_secrets, redaction_prose.mask_prose):
            elapsed = []
            for size in (100_000, 200_000):
                n = size - len(tail)
                text = (unit * (n // len(unit))).ljust(n) + tail
                start = time.process_time()
                shown = clean(text)
                elapsed.append(time.process_time() - start)
                self.assertTrue(hidden(shown, parts))
                self.assertTrue(shown.startswith(unit) and shown.endswith(" Done."))
            self.assertLess(elapsed[1], 4.0)
            self.assertLess(elapsed[1], elapsed[0] * 3 + 0.1)


class CorpusTest(unittest.TestCase):
    def test_project_labels_keep_the_same_mask_when_reused_as_selectors(self) -> None:
        for prefix, size in (("sk_" + "test_", 20), ("gh" + "p_", 36), ("xa" + "pp-", 30)):
            body = "Z" + "a" * (size - 2) + "9"
            for root, separator, opener, tail in itertools.product(
                ("team", "work/team"),
                ("-", "%2D", "&#45;", "-\u200b"),
                (prefix, "".join(f"%{ord(c):02X}" for c in prefix)),
                ("", "\u0301", ". Next sentence."),
            ):
                start = root + separator + opener
                shown = rows.redact_project_label(start + body + tail)
                self.assertTrue(shown == start + patterns.SECRET_MARKER + tail.lstrip("\u0301"))
                self.assertTrue(rows.redact_project_label(shown) == shown)
            for cue, join in itertools.product(
                ("password", "pass\u200bword"), ("=", "%3D", "&#61;")
            ):
                marker = "violet" + str(742815)
                text = "team-" + prefix + body + " " + cue + join + marker
                shown = rows.redact_project_label(text)
                self.assertFalse(body in shown or marker in shown)
                self.assertTrue(
                    rows.redact_project_label("<b>login: " + "a" * 16400 + "-" + text)
                    == patterns.SECRET_MARKER
                )

    def test_project_headers_keep_literal_pluses_and_values_inside_comments_private(self) -> None:
        value = "violet" + str(742815)
        for dash, (header, prefix), join, comment in itertools.product(
            ("-", "%2D", "-\r\n", "%2D%0A"),
            (("Cookie", "id="), ("X-API-Key", ""), ("Authorization", "Bearer ")),
            (": ", " : ", '": "', ": \r\n ", "%3A%20"),
            (False, True),
        ):
            label = "team" + dash + header + join + prefix + "test+" + value
            if '"' in join:
                label += '"'
            if comment:
                label = "<!--" + label + " -->"
            shown = rows.redact_project_label(label)
            self.assertTrue(value not in shown and patterns.SECRET_MARKER in shown)
        for dash, separator, scheme in itertools.product(
            ("-", "%2D"), ("=", ", ", "%3D", "&#44; "), ("Custom ", "Bearer ")
        ):
            label = "team" + dash + "Authorization" + separator + scheme + value
            self.assertFalse(value in rows.redact_project_label(label))

    def test_unmatched_focus_keeps_values_private_across_the_selector_colon(self) -> None:
        value = "violet" + str(742815)
        for root, (cue, prefix), space in itertools.product(
            ("team-", "team%2D", "team&#45;"),
            (("Cookie", "id="), ("X-API-Key", ""), ("Authorization", "Bearer ")),
            (" ", "\r\n "),
        ):
            focus = (root + cue, space + prefix + value)
            self.assertFalse(value in ":".join(project_context.masked_focus(focus)))
        for cue in ("password", "api_key", "token", "https://user"):
            whole = cue + ":" + value + ("@host/x" if cue.startswith("https") else "")
            harness, _, sid = whole.partition(":")
            self.assertFalse(value in ":".join(project_context.masked_focus((harness, sid))))

    def test_only_an_exact_published_focus_keeps_its_original_identity(self) -> None:
        for dash, cue in itertools.product(("-", "%2D"), ("Cookie: id=", "X-API-Key: ")):
            value = "violet" + str(742815)
            sid = "team" + dash + cue + value
            row = {"harness": "claude", "sid": sid}
            for harness in ("claude", "codex", sid):
                focus = project_context._published_focus((harness, sid), [row], [])
                self.assertTrue(focus and (focus["sid"] == sid) == (harness == "claude"))
                if harness != "claude":
                    self.assertFalse(value in str(focus))

    def test_a_clipped_project_label_survives_a_quiet_reload(self) -> None:
        for dash, scheme, keep in itertools.product(
            ("-", "%2D"), ("Bearer", "Basic"), range(len(patterns.SECRET_MARKER))
        ):
            header = f"{dash}Authorization: {scheme} "
            pad = history.FIELD_CAP_CHARS - len(header) - keep
            label = "n" * pad + header + "Q" * 30
            saved = history._text(label, project=True)
            self.assertFalse("Q" * 6 in saved)
            self.assertTrue(saved == history._text(saved, project=True))

    def test_project_labels_stay_stable_when_a_second_header_touches_the_first(self) -> None:
        value = "violet" + str(742815)
        for dash, first, body, tail in itertools.product(
            ("-", "%2D", "&#45;", "/"),
            ("Authorization%3A+Bearer+", "Cookie: id=", "X-API-Key%3A+"),
            ("", value),
            ("-Cookie: id=" + value, "%0D%0ADocs", "%22"),
        ):
            shown = rows.redact_project_label("team" + dash + first + body + tail)
            self.assertTrue(rows.redact_project_label(shown) == shown)

    def test_a_longer_project_mask_never_shows_what_the_plain_reading_hides(self) -> None:
        # Each added mask can swallow the cue of a later one. Compare every
        # chain with the same filter without its added readings.
        values = [
            word + str(number)
            for word, number in (("violet", 742815), ("falcon", 851739), ("walrus", 306192))
        ]
        plain = {}
        labels = [
            start + values[0] + join + header + values[1] + fold + values[2]
            for start, join, header, fold in itertools.product(
                ("team---token ", "team-X-API-Key: ", "team-Cookie: id=", "Authorization=", "->"),
                ("%3B-", "%20-", "&#59;-", "%2C%2D", "-", "%2D", "-_", "%3Bindigo-"),
                ("Authorization=", "Authorization%3A+Bearer+", "Cookie: id=", "Bearer "),
                ("=\r\n ", "\r\n%0A ", ", ", "%20", "Cookie: \r\n"),
            )
        ]
        with (
            patch.object(rows, "_project_headers", return_value=()),
            patch.object(rows, "_clipped_label", return_value=()),
        ):
            for label in labels:
                plain[label] = rows.redact_project_label(label)
        self.assertTrue(any(plain[label].count(patterns.SECRET_MARKER) > 1 for label in labels))
        for index, label in enumerate(labels):
            shown = rows.redact_project_label(label)
            with self.subTest(case=index):
                self.assertFalse(any(v in shown and v not in plain[label] for v in values))
                self.assertTrue(rows.redact_project_label(shown) == shown)

    def test_a_wider_clipped_mask_never_shows_what_a_one_line_reading_hides(self) -> None:
        # The value under a later header. Saved history and popups join the lines first,
        # so compare both with the same filter without its wider clipped masks.
        # No axis has a multiple of five entries, so the sample still pairs them all.
        labels = [
            start + first + glue + header + fold + value
            for start, first, glue, header, fold, value in itertools.product(
                ("->", "->\r\n", "->rd=", "->=", "-%3E", "->kie: id="),
                ("", "Zq7w" + "R4x", "a1b2" + ".c3d4", "violet" + str(742815)),
                ("|", "-", ".", "+", "&lt;", "\u200b", "<b>", "%3B"),
                ("Cookie: id=", "X-API-Key:", "Authorization: Bearer", "api-key: "),
                ("\r\n", " \n", "\u2028"),
                ("falcon" + str(851739) + "Sigma", "correcthorse" + "battery"),
            )
        ][::5]

        def answers(label: str) -> tuple[str, ...]:
            saved = history._text(label, project=True)
            popup = rows.safe_text(rows.redact_project_label(label), 4096)
            return popup, saved, history._text(saved, project=True)

        with patch.object(rows, "_clipped_label", rows._clipped_line):
            narrow = [answers(label) for label in labels]
        hidden_before = 0
        for index, (label, before) in enumerate(zip(labels, narrow, strict=True)):
            value = "correcthorse" + "battery"
            if not label.endswith(value):
                value = "falcon" + str(851739) + "Sigma"
            hidden_before += value not in before[1]
            with self.subTest(case=index):
                for old, new in zip(before, answers(label), strict=True):
                    self.assertFalse(value in new and value not in old)
        self.assertGreater(hidden_before, len(labels) // 2)

    def test_a_selector_never_repeats_a_random_value_after_any_cookie_spelling(self) -> None:
        pick = random.Random(1936)
        letters = "abcdefghijkmnpqrstuvwxyz"
        for name, join, alphabet, size in itertools.product(
            (
                "Cookie",
                "cookies",
                "Set-Cookie",
                "set-cookie2",
                "%43ookie",
                "Coo\u200bkie",
                '"Cookie"',
            ),
            (":", ": ", ":\r\n ", "%3A%0D%0A%20", "=", ", ", ":<br/>\r\n", ":<p>", ": id=<br>\n"),
            (letters + "23456789", letters + letters.upper(), "0123456789abcdef"),
            (7, 11, 16, 24),
        ):
            value = "".join(pick.choices(alphabet, k=size - 2)) + alphabet[-1] + alphabet[0]
            # A padded value reads as a pair whose name is the value.
            for tail in ("", " and notes", "\r\nNext sentence.", "==", "== and notes"):
                shown = project_context.masked_focus(("claude", name + join + value + tail))
                with self.subTest(name=name, join=join, size=size, tail=tail):
                    self.assertFalse(value in shown[1])
                    self.assertTrue(shown[1].endswith(tail.lstrip("=")))

    def test_ordinary_endings_stay_readable_after_every_added_project_cue(self) -> None:
        for start, word, joiner, ending in itertools.product(
            ("team-_authorization: ", "team-_api-key: ", "team---token ", "team%2DBearer ", "->"),
            ("IPv6", "naïve", "東京", "k8s", "log4net", "PROJ-12345", "2026.12.23.1", "20261201"),
            ("", " ", "-", "_", "%20"),
            ("notes", "guide", "[fr]"),
        ):
            # A code glued to a word is no longer a short code.
            label = start + word + (joiner or " ") + ending
            self.assertTrue(rows.redact_project_label(label) == label)

    def test_project_labels_keep_ordinary_versions_and_literal_pluses(self) -> None:
        for dash, separator, path, language in itertools.product(
            ("-", "%2D"), (": ", ", "), ("100%/", "docs%20", ""), ("PowerShell", "JavaScript")
        ):
            label = f"team{dash}cookie{separator}{path}token+{language}"
            self.assertTrue(rows.redact_project_label(label) == label)
        for dash, word, number in itertools.product(
            ("-", "%2D"), ("version", "release"), ("2", "2026")
        ):
            label = f"team{dash}authorization, {word} {number}"
            self.assertTrue(rows.redact_project_label(label) == label)

    def test_ordinary_project_words_do_not_become_values_after_a_separator(self) -> None:
        for root, word, ending in itertools.product(
            ("repos", "manual/docs"),
            ("fr", "sk", "xapp", "xoxb", "risk", "desk", "task"),
            (
                "getting-started-with-the-command-line",
                "assessment-for-the-quarterly-board-report",
                "tools",
            ),
        ):
            name = f"{root}-{word}-{ending}"
            self.assertTrue(rows.redact_project_label(name) == name)

    def test_escaped_stops_inside_header_and_assignment_operands(self) -> None:
        _, value, parts = spelling("b00000")
        for cue in (
            "Authorization: Custom ",
            "Authorization%3A%20Custom%20",
            "Authorization&#58; Custom ",
        ):
            self.check_operand(cue, "ab&#59;" + value, "ab;" + value, parts)
        for cue in ("password%3D", "pass%77ord="):
            for gap in (r"\"", r"\u0022"):
                self.check_operand(cue, "a" + gap + value, 'a"' + value, parts)
        for gap in (r"\b", r"\u0008"):
            self.check_operand("pa" + gap + "ssword=", value, value, parts)
        for raw in (
            r"{\"sort_key\":\"name\",\"text\":\"a&amp;b\"}",
            r'{"title":"read \"next\" now"}',
        ):
            self.assertTrue(all(raw in result for result in render_text(raw, 4096).values()))

    def check_operand(self, cue: str, body: str, echo: str, parts: tuple[str, ...]) -> None:
        raw = "Before. " + cue + body + " Done."
        for name, shown in render(raw, echo).items():
            with self.subTest(surface=name, prefix=len(cue), operand=len(body)):
                self.assertTrue(hidden(shown, parts))
                if name != "echo":
                    self.assertTrue("Before." in shown and "Done." in shown)

    def test_scheme_spelling_quotes_and_both_joins_are_local_to_the_header(self) -> None:
        _, value, parts = spelling("b00000")
        short = "winter" + chr(115)
        for spelling_kind in (
            r"Cu\u0073tom",
            "&#67;ustom",
            r"\u0043ustom",
            "CustI\u0307m",
            "&amp;#65315;ustom",
            "Custom",
        ):
            for mark in ("", '"'):
                scheme = mark + spelling_kind + mark
                for first, second in ((": ", " "), ("&#58; ", " "), (": ", "%2520")):
                    for suffix in ("", " to&#107;en."):
                        body = short if spelling_kind.startswith("&amp;") else value
                        raw = (
                            "Before. Authorization"
                            + first
                            + scheme
                            + second
                            + body
                            + " Done."
                            + suffix
                        )
                        for name, shown in render(raw, body).items():
                            with self.subTest(
                                surface=name,
                                scheme=len(scheme),
                                first=len(first),
                                second=len(second),
                                suffix=bool(suffix),
                            ):
                                self.assertTrue(hidden(shown, (short,) if body == short else parts))
                                # The raw header can already consume the next
                                # word as its value when the second join is encoded.
                                if name != "echo":
                                    self.assertTrue("Before." in shown)
                                    if second == " ":
                                        self.assertTrue("Done." in shown)

    def test_standalone_bearer_has_its_own_spelling_coverage(self) -> None:
        _, value, parts = spelling("b00000")
        for scheme in ("Be%61rer", "Be%2561rer", "Be&#97;rer", r"Be\u0061rer"):
            for lead in ("Send ", "Authorization: "):
                for name, shown in render(lead + scheme + " " + value + " now", value).items():
                    with self.subTest(surface=name, header=bool(lead.startswith("A"))):
                        self.assertTrue(hidden(shown, parts))

    def test_form_joins_do_not_consume_the_operand_or_the_next_word(self) -> None:
        _, _, parts = spelling("b00000")
        for colon in ("%253A", "%3A"):
            for first, second in (("%2520", "+"), ("+", "%2520"), ("%2520+", "+%2520")):
                for plus in ("+", "%2B"):
                    prefix = "Before. Authorization" + colon + first + "Custom" + second
                    raw = prefix + plus.join(parts) + " Done."
                    for name, shown in render(raw, "+".join(parts)).items():
                        with self.subTest(
                            surface=name, colon=len(colon), gap=len(first), data=len(plus)
                        ):
                            self.assertTrue(hidden(shown, parts))
                            if name != "echo":
                                self.assertTrue("Done." in shown)

    def test_escaped_prose_and_examples_keep_their_source_framing(self) -> None:
        titles = (
            "Password: why it matters",
            "password: step one",
            "token: limits and budgets explained",
            "secret: how it works",
            "client_secret= meaning in oauth",
        )
        for raw in (
            "The token: next&nbsp;step.",
            "The token: next&#44; then click.",
            "Read the URL https://example.org/?q=token%20PowerShell&lang=en",
            'Authorization%3A%20Bearer%20"%3Ctoken%3E" Done.',
            *(
                "Open https://example.com/s?q=" + quote(title, safe="") + "&hl=en now"
                for title in titles
            ),
        ):
            for name, shown in render(raw, "").items():
                with self.subTest(surface=name, size=len(raw)):
                    self.assertTrue(patterns.SECRET_MARKER not in shown)
                    if name != "echo":
                        self.assertTrue(raw in shown)

    def test_split_operands_remain_private_beside_prose(self) -> None:
        parts = ("Orch" + "id", "Riv" + "er", "Bir" + "ch")
        for gap in ("%2C", "%252C", "&#59;", r"\u0026", "%20"):
            for cue in ("password=", "secret: ", "pa&#115;sword="):
                raw = cue + gap.join(parts)
                self.assertTrue(hidden(rows.redact_secrets(raw), parts))

    def test_adjacent_escapes_examples_and_overlapping_operands(self) -> None:
        _, value, parts = spelling("b00000")
        example = "Authorization: Bearer '%3Ctoken%3E'"
        for prefix in (r"\ud800\u0041", "%ED%A0%80%41", "a" + "\u0315\u0300" * 128, example):
            for cue in ("tok&#101;n=", "Authorization&#58;\nToken\n"):
                body = "Orch" + "id%252C" + value
                shown = rows.redact_secrets(prefix + " " + cue + body + " Done.")
                self.assertTrue(prefix in shown and hidden(shown, parts) and "Done." in shown)
        for count in (16, 32):
            raw = ("password%3D" + value + "%252C") * count + " Done."
            self.assertTrue(hidden(rows.redact_secrets(raw), parts))
        for sep, decoded in (("%2C", ","), ("%252C", ",")):
            words = ["cmd", "password%3D" + sep.join(parts)]
            for echo in (sep.join(parts), decoded.join(parts)):
                self.assertTrue(
                    hidden(value_scrub.scrub_values(echo, word_masks.masked_values(words)), parts)
                )
        for colon in (":", "%253A"):
            body = "+".join(parts)
            raw = "Au%74horization" + colon + " Custom " + body
            self.assertTrue(hidden(rows.redact_secrets(raw), parts))

    def test_direction_keeps_header_evidence_across_both_cleanups(self) -> None:
        first = "riv" + "er" + str(7)
        login = "win" + "ter" + str(9)
        for cue in (
            "Use t%6Fken=",
            "Use token%3D",
            "Open https://x.example/cb?a=1%26token%3D",
            "Use pa&#115;sword=",
            "Use " + "".join(chr(ord(c) + 65248) for c in "pass") + "word=",
            r"Use token\u003d",
            r"pa\u0073sword=",
        ):
            isolated = cue.startswith("pa")
            tail = " times" if isolated else "Then run it."
            body = first + "st" if isolated else login
            raw = (
                cue
                + ("" if isolated else first)
                + "\nAuthorization:"
                + ("\n" if isolated else " Basic\n")
                + body
                + (" 8" if isolated else "\n")
                + tail
            )
            with self.subTest(index=len(cue), isolated=isolated):
                shown = render_text(raw, 4096)
                self.assertTrue(body not in shown["direction"] and tail in shown["direction"])
                if not isolated:
                    self.assertTrue(first not in shown["model"])
                prose = redaction_prose.mask_prose(
                    headers.protect_header_sentence(raw), direction=True
                )
                for _ in range(2):
                    prose = " ".join(rows.safe_text(prose, 4096, expanded=False).split())
                    self.assertTrue(body not in prose)

    def test_overlapping_echoes_hide_both_ends_in_either_order(self) -> None:
        _, _, parts = spelling("b00000")
        for sequence in (parts, parts[::-1]):
            left, right = "!".join(sequence[:2]), "!".join(sequence[1:])
            for old, new in ((left, right), (right, left)):
                words = ["cmd", "--token", old, "password%3D" + new]
                values: list[str] = word_masks.masked_values(words)
                self.assertTrue(old in values and new in values)
                self.assertTrue(
                    hidden(rows.redact_title(words, word_masks.mask_words(words), 4096), parts)
                )
                for show in (value_scrub.scrub_values, check_results._scrubbed_tail):
                    result = show("Before " + "!".join(sequence) + " Done.", values)
                    self.assertTrue(hidden(result, parts))
                    self.assertTrue("Before" in result and "Done." in result)
        for size in (64, 128):
            echo = "!".join(parts * size)
            values = ["!".join(pair) for pair in itertools.pairwise((*parts, parts[0]))]
            self.assertTrue(hidden(value_scrub.scrub_values(echo, values), parts))

    def test_colour_boundaries_survive_competing_registrations(self) -> None:
        _, value, parts = spelling("b00000")
        for escape in (chr(27) + "[32m", chr(155) + "31m"):
            for other in ("m" + value, escape.join(spelling("422222")[2])):
                words = ["cmd", "--token", value, "password%3D" + other]
                values = word_masks.masked_values(words)
                self.assertTrue(value in values and other in values)
                for prefix in ("", escape):
                    echo = "Before " + prefix + value + chr(27) + "[0m Done."
                    for show in (value_scrub.scrub_values, check_results._scrubbed_tail):
                        result = show(echo, values)
                        self.assertTrue(hidden(result, parts))
                        self.assertTrue("Before" in result and "Done." in result)

    def test_readers_keep_long_values_private_across_unlisted_headers_and_separators(self) -> None:
        _, plant, parts = spelling("b00000")
        for cue, gap in (
            ("auth", " "),
            ("Cookie:", " "),
            ("Cookie:", " => "),
            ("Authorization:", ": "),
            ("X-Api-Key:", "=\n"),
            ("PGPASS", "="),
            ("credentials", "="),
            ("X-Api-Key:", "\n"),
            ("password", "\n"),
            ("password", "\u00a0"),
            ("token", " => "),
            ("client_secret", "->"),
            ("passcode", ": "),
        ):
            line = cue + gap + plant
            short = "Start. <b> " + line + " Done."
            edge = (short + " ordinary words " * 1100)[:16384]
            self.assertTrue(rows.redact_secrets(edge).startswith(rows.redact_secrets(short)))
            self.assertTrue(rows.redact_secrets(edge + " ").startswith("Start."))
            self.check_long_windows(line, parts)
            if cue.endswith(":"):
                self.check_long_windows(cue + gap + "'" + plant + "'", parts)

    def test_readers_never_see_a_long_value_after_another_cue_or_linking_word(self) -> None:
        raw, plant, parts = spelling("b00000")
        for line in (CUES[4] + " " + raw, CUES[6] + " " + raw, CUES[11] + " is " + plant):
            self.check_long_windows(line, parts)

    def check_long_windows(self, line: str, parts: tuple[str, ...]) -> None:
        for at_start in (True, False):
            padding = " ordinary words " * 1100
            body = (line + padding) if at_start else (padding + line)
            text = "Start. <b> " + body + " Done."
            for name, shown in render_text(text, len(text) * 2).items():
                with self.subTest(surface=name, at_start=at_start):
                    # Direction keeps the beginning and output keeps the end.
                    if (name == "direction" and not at_start) or (name == "output" and at_start):
                        self.assertIn("ordinary words", shown)
                    else:
                        self.assertTrue(hidden(shown, parts))
                        self.assertIn("Start." if at_start else "Done.", shown)

    def test_readers_keep_protection_when_a_change_edits_an_unsampled_case(self) -> None:
        selected, outside = "000000", "000001"
        old = {selected: "11111111", outside: "00000000"}
        improved = dict.fromkeys(old, "11111111")
        with (
            patch(f"{__name__}.IDS", list(old)),
            patch(f"{__name__}.sample", return_value={selected}),
            patch(f"{__name__}.SNAPSHOT") as snapshot,
            patch(f"{__name__}.predecessor") as prior,
            patch(f"{__name__}.verdict", side_effect=old.__getitem__),
            patch(f"{__name__}.summary"),
            patch(f"{__name__}.check_long_messages"),
        ):
            prior.return_value = json.dumps(improved)
            snapshot.read_text.return_value = json.dumps(old)
            with self.assertRaisesRegex(AssertionError, outside):
                check_corpus(compare_base=True)
            prior.return_value = json.dumps(old)
            snapshot.read_text.return_value = json.dumps(improved)
            with self.assertRaisesRegex(AssertionError, outside):
                check_corpus(compare_base=True)

    def test_readers_get_the_seeded_full_product_in_both_lengths(self) -> None:
        ids = ["000000", "000001", "000002"]
        with (
            patch(f"{__name__}.IDS", ids),
            patch(f"{__name__}.sample", return_value={ids[0]}),
            patch(f"{__name__}.SNAPSHOT") as snapshot,
            patch(f"{__name__}.verdict", return_value="11111111") as observe,
            patch(f"{__name__}.summary"),
            patch(f"{__name__}.check_long_messages") as long_run,
        ):
            snapshot.read_text.return_value = json.dumps(dict.fromkeys(ids, "11111111"))
            check_corpus(seed=1)
            expected = ids.copy()
            random.Random(1).shuffle(expected)
            self.assertEqual([call.args[0] for call in observe.call_args_list], expected)
            long_run.assert_called_once_with(expected)

    def test_readers_cannot_gain_an_undeclared_difference_or_a_malformed_snapshot(self) -> None:
        with patch(f"{__name__}.IDS", ["000000"]):
            with self.assertRaisesRegex(AssertionError, "000000 invalid verdicts"):
                read_snapshot(json.dumps({"000000": "x1111111"}))
            with self.assertRaisesRegex(AssertionError, "000000 undeclared"):
                read_snapshot(json.dumps({"000000": "10101010"}))
            with self.assertRaisesRegex(AssertionError, "000000"):
                read_snapshot("{}")
            with (
                patch(f"{__name__}.sample", return_value={"000000"}),
                patch(f"{__name__}.SNAPSHOT") as snapshot,
                patch(f"{__name__}.verdict", return_value="11111100"),
                patch(f"{__name__}.summary"),
                patch(f"{__name__}.check_long_messages"),
            ):
                snapshot.read_text.return_value = json.dumps({"000000": "00000000"})
                with self.assertRaisesRegex(AssertionError, "000000"):
                    check_corpus()

    def test_readers_are_protected_in_every_long_text_window(self) -> None:
        _, _, parts = spelling("b00000")
        for name in ("page", "clip", "row", "model", "direction", "output"):
            answers = dict.fromkeys(SURFACES[:6], patterns.SECRET_MARKER)
            answers[name] = "Opening. " + patterns.SECRET_MARKER + parts[1][:5] + " Closing."
            with (
                patch(f"{__name__}.render_text", return_value=answers),
                self.assertRaisesRegex(AssertionError, name),
            ):
                check_long_messages(["b00000"])

    def test_a_reader_never_sees_a_five_letter_stem_beside_a_marker(self) -> None:
        snapshot = read_snapshot(SNAPSHOT.read_text(encoding="utf-8"))
        case = next(c for c in sorted(sample()) if snapshot[c] == "11111111")
        raw, plant, parts = spelling(case)
        shown = render(raw, plant)
        shown["page"] += parts[1][:5]
        with (
            patch(f"{__name__}.render", return_value=shown),
            patch(f"{__name__}.sample", return_value={case}),
            patch(f"{__name__}.summary"),
        ):
            self.assertTrue(verdict(case)[0] == "0")
            with self.assertRaisesRegex(AssertionError, f"{case} newly visible on page"):
                check_corpus()

    def test_readers_keep_every_protection_in_the_sample(self) -> None:
        with patch(f"{__name__}.summary") as report:
            check_corpus()
        self.assertEqual(10, report.call_count)
        self.assertEqual("Command cases 672, visible 0", report.call_args_list[-1].args[0])
        self.assertIn("cases 512,", report.call_args_list[0].args[0])

    def test_readers_get_every_spelling_axis_on_each_run(self) -> None:
        self.assertEqual(20736, len(set(IDS)))
        self.assertTrue(sample() == set(random.Random(1869).sample(IDS, 512)))
        for i, axis in enumerate(AXES):
            self.assertEqual(set(range(len(axis))), {int(c[i], 16) for c in sample()})
        _, plant, parts = spelling("000000")
        for shown in render(plant, plant).values():
            self.assertTrue(all(part in shown for part in parts))

    def test_readers_cannot_lose_a_hidden_value_in_an_edited_snapshot(self) -> None:
        with self.assertRaisesRegex(AssertionError, "000000"):
            compare("000000", "11111111", "11111110")

    def test_readers_get_matching_answers_outside_the_declared_differences(self) -> None:
        with self.assertRaisesRegex(AssertionError, "000000"):
            agree("000000", "11111111", "11111110")

    def test_readers_are_protected_even_if_only_a_middle_fragment_survives(self) -> None:
        _, _, parts = spelling("000000")
        self.assertFalse(hidden(patterns.SECRET_MARKER + parts[1], parts))


CUES = (
    "Authorization: Bearer",
    "DB_PASSWORD",
    "--password",
    "SESSION",
    "token",
    "pwd",
    "secret",
    "api_key",
    "--token",
    "-p",
    "Authorization: Basic",
    "password",
)
SEPARATORS = (" ", "\t", "=", ": ", ":", " = ")
QUOTES = ("", "'", '"')
ENCODINGS = ("raw", "percent", "hidden", "markup")
TAILS = ("", " next", ";", ",", ")", " && done")
JOINERS = ("", "-", "_", ".")
AXES = (CUES, SEPARATORS, QUOTES, ENCODINGS, TAILS, JOINERS)
IDS = [
    "".join(row) for row in itertools.product(*["0123456789abcdef"[: len(axis)] for axis in AXES])
]


def sample() -> set[str]:
    return set(random.Random(1869).sample(IDS, 512))


def spelling(case: str) -> tuple[str, str, tuple[str, ...]]:
    cue, sep, quote, encoding, tail, joiner = (
        axis[int(index, 16)] for axis, index in zip(AXES, case, strict=True)
    )
    if encoding == "percent":
        sep = "".join(f"%{ord(ch):02X}" for ch in sep)
    elif encoding in {"hidden", "markup"}:
        cue = cue[:-1] + ("\u200b" if encoding == "hidden" else "<b>") + cue[-1]
    parts = ("Orchid" + case[:2], "River" + case[2:4], "Birch" + case[4:])
    plant = joiner.join(parts)
    return cue + sep + quote + plant + quote + tail, plant, parts


def hidden(shown: str, parts: tuple[str, ...]) -> bool:
    return patterns.SECRET_MARKER in shown and not any(
        part[i : i + 5] in shown for part in parts for i in range(len(part) - 4)
    )


def verdict(case: str) -> str:
    raw, plant, parts = spelling(case)
    shown = render(raw, plant)
    return "".join("1" if hidden(shown[name], parts) else "0" for name in SURFACES)


# Mixed observations on the predecessor, in SURFACES order. No entry can override
# a hidden bit. A partial improvement must be recorded before it can become mixed.
DIFFERENCES = {
    "11111100": "The text recognizers see a span that the split argv parser misses, leaving echo without a value.",
    "11111110": "Argv masks a word but does not recover the bare value for echo.",
    "00011010": "Prose and argv treat assignments as private, but argv does not supply a matching echo value.",
    "00011011": "Prose and argv protect assignments outside the page grammar and echo knows the value.",
    "00011000": "Only prose and direction recognize the assignment after normalizing words.",
}


def compare(case: str, before: str, after: str) -> None:
    for name, old, new in zip(SURFACES, before, after, strict=True):
        if old == "1" and new == "0":
            raise AssertionError(f"{case} newly visible on {name}")


def agree(case: str, expected: str, observed: str) -> None:
    if len(set(observed)) > 1 and (observed != expected or observed not in DIFFERENCES):
        raise AssertionError(f"{case} undeclared surface disagreement")


def read_snapshot(data: str) -> dict[str, str]:
    rows: dict[str, str] = json.loads(data)
    if list(rows) != IDS:
        raise AssertionError(
            "Missing or reordered case " + next(iter(set(IDS) - set(rows)), "index")
        )
    for case, bits in rows.items():
        if not isinstance(bits, str) or len(bits) != len(SURFACES) or set(bits) - set("01"):
            raise AssertionError(f"{case} invalid verdicts")
        agree(case, bits, bits)
    return rows


def check_skipped_prefixes() -> None:
    _, value, parts = spelling("b00000")
    for flag, gap, prefix, suffix in itertools.product(
        ("--service-key", "--token", "--password", "--client-secret"),
        (",", ", ", "%2C", "&#44;"),
        ("-p", "-P"),
        ("$" + value, "os." + value, value + "(x)"),
    ):
        if suffix.startswith("$"):
            aliases = word_masks.masked_values(["cmd", *(flag + gap + prefix + suffix).split()])
            if prefix + suffix not in aliases or suffix not in aliases:
                raise AssertionError("Missing whole or short echo alias")
        for echo in (prefix + suffix, suffix):
            for name, shown in render(flag + gap + prefix + suffix, echo).items():
                if not hidden(shown, parts):
                    raise AssertionError(f"Short option after {flag} on {name}")
    for flag, gap, lead in itertools.product(
        ("--service-key", "--token", "-p"), ("\ufe0f", "\u200b", " "), ("$", "<token>")
    ):
        raw = flag + gap + "\x1b[0m" + lead + value
        for name, shown in render(raw, lead + value).items():
            if not hidden(shown, parts):
                raise AssertionError(f"Colour reset after {flag} on {name}")


def check_output_windows() -> None:
    _, value, parts = spelling("b00000")
    for size in (31, 42):
        operand = parts[1] * size
        for key, echoes in itertools.product(("AccountKey", "SharedAccessKey"), ([], [parts[0]])):
            raw = key + "=" + operand + "==; " + " ".join(echoes)
            shown = check_results._scrubbed_tail(raw, echoes)
            if key not in shown or not hidden(shown, parts[1:2]):
                raise AssertionError("A single scalar lost its label")
        for prefix, tail in (
            ("X-Api-Key: " + parts[0] + " ", ""),
            ("- redis-cli -a ", ""),
            ("AccountKey=" + parts[0] + " ", " Authorization: Bearer " + parts[1]),
        ):
            raw = value + " " + prefix + operand + tail
            if not hidden(check_results._scrubbed_tail(raw, []), parts[:1]):
                raise AssertionError("Clipped output became visible")
        for flag in ("--service-key", "--client-secret"):
            call = shell_calls._ShellCall(
                1.0, "/w", {"command": "pytest " + flag + "=\t" + operand}
            )
            aliases = call.masked_values
            if operand in aliases.earlier or not hidden(
                check_results._scrubbed_tail(value + " " + operand, aliases), parts
            ):
                raise AssertionError("Echo changed the earlier cut")
    for selector in ("\ufe0f", "\u200b"):
        raw = "--passwd" + selector + ' 6"' + value + "`sshpass -p \x00" + value[0]
        if not hidden(check_results._scrubbed_tail(raw, []), parts):
            raise AssertionError("Overlapping login masks exposed output")


def joined_operand(gap: str, value: str) -> str:
    return gap.format(value) if "{}" in gap else gap + value


def check_shell_arguments() -> None:
    _, _, parts = spelling("b00000")
    for gap in ("\n", "\r\n", "\u2028", "\u2029", "\x85", "\v", "\f", "\x1c", "\n\n"):
        for flag, join in itertools.product(
            ("--token", "--service-key"), (" ,= ", " , = ", " = ", ",= ", " ,=", ",=", ",", "=, ")
        ):
            body = gap.join(parts)
            command = "pytest " + flag + join + shlex.quote(body) + " -q"
            call = shell_calls._ShellCall(1.0, "/w", {"command": command})
            part = call.parts[0]
            words = list(part.raw)
            if not any(word.endswith(body) for word in words):
                raise AssertionError("Shell split a quoted argument")
            for shown in (
                " ".join(word_masks.mask_words(words)),
                shell_lexer._check_line(part.words, part.raw, results=call.redactions),
                check_results._scrubbed_tail(body + " -q", call.masked_values),
                value_scrub.scrub_values(body + " -q", word_masks.masked_values(words)),
            ):
                if not hidden(shown, parts) or "-q" not in shown:
                    raise AssertionError("Lost a command boundary at a quoted line break")


def check_command_boundaries() -> None:
    check_shell_arguments()
    _, value, parts = spelling("b00000")
    for flag, middle in itertools.product(("--token", "--service-key"), parts):
        label = "Ops " + flag + "-" + middle
        if tracker_statuses.status_word(label) == label:
            raise AssertionError("Hyphenated operand visible")
        for raw in (flag + " ," + middle + "= " + value, flag + "<b>" + middle + " = x"):
            if any(not hidden(shown, (middle,)) for shown in render(raw, middle).values()):
                raise AssertionError("Intermediate operand visible")
    for gap in (" ", "\n", "\r\n"):
        body = gap.join(parts)
        raw = "X-Api-Key: " + body + gap + "Authorization: Bearer " + value
        for echo in (body, parts[-1]):
            if any(not hidden(shown, parts) for shown in render(raw, echo).values()):
                raise AssertionError("Key fragment visible")
    for end in ("public", "visible"):
        raw = "Try `redis-cli -a " + value + "` and use -a " + end
        if any(end not in shown for shown in render(raw, end).values()):
            raise AssertionError("Login crossed closing code span")


def check_public_words() -> None:
    for flag, tag, word, end in itertools.product(
        ("--service-key", "--token"),
        ("b", "i", "em", "strong", "code"),
        ("Example", "examples", "required"),
        (".", " here"),
    ):
        raw = f"Use {flag}, <{tag}>{word}</{tag}>{end}"
        for surface, shown in render(raw, word).items():
            if surface != "direction" and word not in shown:
                raise AssertionError(f"Lost {tag} example on {surface}")
    for raw, word in (
        ("Use <code>--token</code>, <code>--force</code> here", "--force"),
        ("Start with --api-key\nregion = east", "east"),
        ("Start with --token\r\nname = value here", "value"),
        ("pytest --auth mode = basic", "basic"),
    ):
        if any(word not in shown for shown in render(raw, word).values()):
            raise AssertionError(f"Lost {word}")


def check_labels() -> None:
    _, _, parts = spelling("b00000")
    body = "".join(c for c in "".join(parts) if c.isalpha())
    for ending, size in itertools.product(("file", "stdin"), (14, 15)):
        for name, visible in (
            ("gl" + "pat-" + body[:size], size + len(ending) + 1 < 20),
            ("gl" + "pat-" + body[:11] + "-key", False),
            ("service-key", True),
        ):
            label = "Ops --" + name + "-" + ending
            words = tracker_statuses.UnmappedWords()
            for entry in ("Ready", label, "Done"):
                words.add(entry)
            snapshot = words.snapshot().unmapped
            record = {"read_at": 1, "settings": "", "unmapped": list(snapshot), "truncated": False}
            parsed = tracker_statuses._parse(record, "", 2)
            if not parsed or any(
                (label in labels) != visible or not {"Ready", "Done"}.issubset(labels)
                for labels in (snapshot, parsed.words.unmapped)
            ):
                raise AssertionError("Incorrect label screening")


def check_warnings() -> None:
    warning = "Never deploy to production."
    _, value, parts = spelling("b00000")
    for flag, join, br in itertools.product(
        ("--token", "--password", "--client-secret", "--service-key"),
        ("=,", " '", ' "' + value),
        ("\n", "\r\n"),
    ):
        for name, shown in render_text("Remove " + flag + join + br + warning, 4096).items():
            if warning not in shown or (value in join and not hidden(shown, parts)):
                raise AssertionError(f"Warning after {flag} on {name}")


def check_commands() -> None:
    check_warnings()
    check_skipped_prefixes()
    check_labels()
    check_output_windows()
    check_public_words()
    check_command_boundaries()
    check_header_readings()
    # These operands need different echoes or several words. Keep the
    # append-only six-axis snapshot comparable to its predecessor.
    _, value, parts = spelling("b00000")
    body = " ".join(parts)
    commands = [
        (flag + joined_operand(gap, value), value)
        for flag, gap in itertools.product(("--token", "--service-key"), COMMAND_JOINS)
    ]
    for quote_char in QUOTES[1:]:
        for gap in (" , ", "\ufe0f", "%2C"):
            commands.extend(
                ("pytest --token" + gap + quote_char + body + end, body) for end in ("", quote_char)
            )
    commands.extend(
        ("password%3D" + start + comma + value, value)
        for start, comma in itertools.product(("", "null"), ("%2C", "%252C", "&#44;"))
    )
    for group in (
        pasted_examples,
        launcher_examples,
        unclosed_examples,
        launched_chain_examples,
        unclosed_chain_examples,
        colour_pair_examples,
        webhook_examples,
    ):
        commands.extend(group())
    for index, (text, echo) in enumerate(commands):
        for surface, shown in render(text, echo).items():
            if not hidden(shown, parts):
                raise AssertionError(f"command {index} visible on {surface}")
    summary(f"Command cases {len(commands)}, visible 0")


def check_long_messages(cases: list[str]) -> None:
    # Main withheld these messages outright. Even spellings visible on every
    # short surface must stay private here. Batch them to keep the PR run small.
    for offset in range(0, len(cases), 512):
        batch = cases[offset : offset + 512]
        lines = [spelling(case)[0] for case in batch]
        # Put a plant inside both the direction prefix and the output tail.
        raw = (
            "Opening. <b> "
            + lines[0]
            + "\n"
            + "ordinary words " * 1100
            + "\n"
            + "\n".join(lines)
            + "\nEnd of the examples. Closing."
        )
        answers = render_text(raw, len(raw) * 2)
        for name in SURFACES[:6]:
            shown = answers[name]
            if not hidden(shown, ("Orchid", "River", "Birch")):
                raise AssertionError(
                    f"Newly visible long message value on {name} in batch {offset}"
                )


def check_corpus(
    *, seed: int | None = None, update: bool = False, compare_base: bool = False
) -> None:
    expected = read_snapshot(SNAPSHOT.read_text(encoding="utf-8"))
    selected = sample()
    baseline = expected
    if compare_base and (data := predecessor(SNAPSHOT)) is not None:
        baseline = read_snapshot(data)
        for case, bits in baseline.items():
            compare(case, bits, expected[case])
            if bits != expected[case]:
                selected.add(case)
    cases = IDS.copy() if seed is not None or update else sorted(selected)
    if seed is not None:
        summary(f"Redaction seed {seed}")
        random.Random(seed).shuffle(cases)
    results = {case: verdict(case) for case in cases}
    summary(
        f"Redaction cases {len(results)}, mixed {sum(len(set(bits)) > 1 for bits in results.values())}"
    )
    for i, name in enumerate(SURFACES):
        gains = sum(bits[i] > baseline[c][i] for c, bits in results.items())
        losses = sum(bits[i] < baseline[c][i] for c, bits in results.items())
        summary(f"- {name} newly hidden {gains}, newly visible {losses}")
    for case, bits in results.items():
        compare(case, expected[case], bits)
        agree(case, bits if update else expected[case], bits)
    check_commands()
    check_long_messages(cases)
    if update:
        SNAPSHOT.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--update", action="store_true")
    mode.add_argument("--compare-base", action="store_true")
    mode.add_argument("--seed", type=int)
    check_corpus(**vars(parser.parse_args()))
