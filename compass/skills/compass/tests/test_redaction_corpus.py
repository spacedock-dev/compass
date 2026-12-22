"""Generated spelling product. After improving the filter, lock in the new hidden bits with

python3 -m compass.skills.compass.tests.test_redaction_corpus --update

Use --seed N to replay a full scheduled run. The six case indices below are append-only.
"""

from __future__ import annotations

import argparse
import itertools
import json
import random
import shlex
import sys
import time
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

from compass_runtime import project_context, records, transcripts
from compass_runtime.annotations import direction_review
from compass_runtime.redaction import headers, lexer, output, recognition
from compass_runtime.redaction import words as word_masks
from compass_runtime.redaction.patterns import _CREDENTIAL_LIKE_RE
from compass_runtime.redaction.spans import _marked_view
from compass_runtime.redaction.view import _OPERAND_END, _cue_view, _CueView

from .redaction_surfaces import SURFACES, predecessor, render, render_text, summary
from .support import make_config

SNAPSHOT = Path(__file__).with_name("fixtures") / "redaction-verdicts.json"


class ReaderOperands(unittest.TestCase):
    def check_private(self, raw: str, echo: str, *fragments: str) -> None:
        for surface, shown in render(raw, echo).items():
            with self.subTest(surface=surface):
                self.assertTrue(records.SECRET_MARKER in shown)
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
            self.assertTrue(hidden(records.redact_secrets(raw), parts))
            self.assertLessEqual(stop.search.call_count, 2)

    def test_a_reader_keeps_a_cut_label_and_the_sentence_after_a_masked_assignment(self) -> None:
        label = "/review token: ordinary…"
        for shown in render_text(label, 4096).values():
            self.assertEqual(shown, label)
        for mark in ("'", '"'):
            body = "x" * 513
            raw = "Before password=" + mark + body + mark + "\r\nThen run it."
            once = records.redact_secrets(raw)
            self.assertEqual(
                records.mask_prose(once),
                "Before password=" + records.SECRET_MARKER + " Then run it.",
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
                self.assertFalse(login in (transcripts.prompt_title(config, raw, limit) or ""))
            for word in ("Review", "Then"):
                self.assertTrue(
                    word
                    in records.mask_prose(records.redact_secrets(first) + line + word + " this.")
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
            raw = "password=" + mark + records.SECRET_MARKER + mark + "\n" + word + " this."
            self.assertFalse(word in records.mask_prose(raw).split())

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
                shown = records.redact_output(raw, raw, tail_limit=180)[-180:]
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
                shown = project_context._scrubbed_tail(raw, [])
                self.assertFalse(login in shown)
                if mark == '"':
                    self.assertTrue(shown == records.SECRET_MARKER)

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
                "https://u:password=" + mark + records.SECRET_MARKER + mark + "\n" + word + " this."
            )
            self.assertFalse(word in records.mask_prose(raw))

    def test_a_reader_can_paste_nested_lookups_without_rescanning_each_word(self) -> None:
        for size, field in itertools.product((16, 32, 64, 128), ("sort_key=", "token=")):
            raw = field * size + "name\nAuthorization: Basic\nRead the manual."
            with patch.object(lexer, "_FIRST_WORD", wraps=lexer._FIRST_WORD) as words:
                self.assertTrue("Read the manual." in records.redact_secrets(raw))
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
                self.assertFalse("xxx" in records.redact_secrets(raw))
            self.assertLessEqual(
                sum(last - first for _, first, last in (c.args for c in fold.call_args_list)),
                size + 512,
            )

    def test_a_reader_can_skip_extra_work_on_long_scalars_and_plain_sentences(self) -> None:
        with patch.object(headers, "_CREDENTIAL_LIKE_RE", wraps=_CREDENTIAL_LIKE_RE) as scalar:
            shown = records.redact_secrets(("token=" + "x" * 64 + " ") * 16)
            self.assertEqual(shown.count(records.SECRET_MARKER), 16)
            self.assertLessEqual(scalar.match.call_count, 16)
        with patch.object(recognition, "_cue_view", wraps=_cue_view) as build:
            raw = "An ordinary sentence. " * 32
            self.assertTrue(records.redact_secrets(raw) == raw)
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
                shown = records.redact_secrets(raw)
                elapsed.append(time.process_time() - start)
                self.assertTrue(hidden(shown, parts))
            self.assertLess(elapsed[1], 4.0)
            self.assertLess(elapsed[1], 3 * elapsed[0] + 0.1)


class ReaderJoins(unittest.TestCase):
    def test_tail_does_not_reveal_an_earlier_word_after_a_long_mask_shrinks(self) -> None:
        _, plant, parts = spelling("b00000")
        for join, size in itertools.product(("\ufe0f", ", ", "\u3164"), (181, 520, 720)):
            raw = plant + " --token" + join + "x" * size + " done"
            for values in ([], ["unused"], ["done"]):
                shown = project_context._scrubbed_tail(raw, values)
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
                results = records.Redactions()
                for alternate in (reverse, not reverse, reverse):
                    argv = other if alternate else words
                    if words == armour and alternate:
                        self.assertTrue(
                            records.masked_values(argv, results=results)
                            == records.masked_values(argv)
                        )
                        continue
                    pytest = words == other == split and alternate
                    full = words != expanded or alternate
                    shown = records.mask_words(argv, results=results, pytest=pytest, expanded=full)
                    self.assertTrue(shown == records.mask_words(argv, pytest=pytest, expanded=full))
                    if words == expanded:
                        raw = " ".join(argv)
                        row = records.safe_text(raw, 4096, results=results, expanded=full)
                        self.assertEqual(plant in row, not full)
                        shown.clear()
                        self.assertEqual(
                            len(records.mask_words(argv, results=results, expanded=full)), len(argv)
                        )

    def test_parsed_call_shares_the_recognition_with_its_title(self) -> None:
        _, plant, parts = spelling("b00000")
        raw = "pytest --token\ufe0f" + plant
        with (
            patch.object(recognition, "_recognize", wraps=records._recognize) as scan,
            patch.object(word_masks, "_recognize", scan),
        ):
            call = project_context._ShellCall(1.0, "/w", {"command": raw})
            part = call.parts[0]
            title = project_context._check_line(part.words, part.raw, results=call.redactions)
            self.assertTrue(hidden(title, parts))
            self.assertEqual(sum(c.args[0] == raw for c in scan.call_args_list), 1)

    def test_collapsed_joins_leave_no_partial_stem(self) -> None:
        _, plant, parts = spelling("b00000")
        for gap, tag in itertools.product(
            ("\u200b" * 5, "\u200b" * 20, "\0" * 5),
            (" <header> ", " <b> ", " <i> <b> ", ' <span class="a"> '),
        ):
            raw = "Use --token" + gap + tag + plant + " end."
            self.assertTrue(hidden(records.mask_prose(raw), parts))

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
                aliases = records.masked_values(raw.split())
                self.assertLess(sum(map(len, aliases)), len(raw) * 20)
                for body in bodies:
                    for echo in (body, body.replace(comma, ",")):
                        self.assertTrue(hidden(project_context._scrubbed_tail(echo, aliases), (b,)))
        for join, sep, quote_char in (("\0", "/", ""), (",", ",", ""), ("\u200b", ",", '"')):
            raw = "cmd --token" + join + quote_char + a + sep + "--password" + join + c + quote_char
            aliases = records.masked_values(raw.split())
            for part in (a, c):
                self.assertTrue(hidden(records.scrub_values(part, aliases), (part,)))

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
                    project_context._command_line(words),
                    project_context._check_line(words),
                    project_context._scrubbed_tail(word, records.masked_values(words)),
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
                    example in shown and "here" in shown and records.SECRET_MARKER not in shown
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
            for shown in (records.redact_secrets(line), direction_review(line, 4096)[0]):
                self.assertEqual(shown.count(records.SECRET_MARKER), count)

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
            for shown in (records.mask_prose(raw, direction=True), direction_review(raw, 4096)[0]):
                self.assertTrue(hidden(shown, parts), n)
        for comma in ("%2C", "%252C"):
            raw = "cmd --api-key<b>\x85a1" + comma + " " + plant
            for shown in (records.mask_prose(raw, direction=True), direction_review(raw, 4096)[0]):
                self.assertTrue(hidden(shown, parts))

    def test_output_retains_the_independent_command_scrub(self) -> None:
        _, plant, parts = spelling("b00000")
        label = "Authorization:"
        call = project_context._ShellCall(1.0, "/w", {"command": "pytest --password " + label})
        for tag, padding in itertools.product(("<b>", "<!-- x -->"), (0, 179, 180, 181)):
            raw = (
                "x" * padding + " Use --token\ufe0f" + tag + " " + label + "\r\n" + plant + " times"
            )
            for values in ([label], call.masked_values, [label, label[:-1], plant[:6]]):
                self.assertTrue(hidden(project_context._scrubbed_tail(raw, values), parts))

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
            values = records.masked_values(words)
            tail = project_context._scrubbed_tail(raw, values)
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
            call = project_context._ShellCall(1.0, "/w", {"command": raw})
            part = call.parts[0]
            for publish in (project_context._check_line, project_context._command_line):
                title = publish(part.words, part.raw, results=call.redactions)
                for shown in (title, records.redact_secrets(title)):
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
        self.assertFalse(any(part in project_context._command_line(words) for part in parts))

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
                    self.assertTrue(records.redact_secrets(raw).startswith(neighbour))
                    cut = records.redact_secrets(raw).index(records.SECRET_MARKER) + 1
                    self.assertTrue(records.redact_clip(raw, cut).endswith(records.SECRET_MARKER))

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
                self.assertFalse(records._lex(records._cue_view(raw), []))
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
                        in records.scrub_values("history", records.masked_values(raw.split()))
                    )

    def readable(self, raw: str, needle: str) -> None:
        words = raw.split()
        for i, shown in enumerate(
            (
                *render_text(raw, 4096).values(),
                " ".join(records.mask_words(words)),
                project_context._command_line(words),
                records.scrub_values("echo " + needle, records.masked_values(words)),
            )
        ):
            with self.subTest(index=i):
                self.assertTrue(needle in shown)

    def test_a_reader_can_search_for_a_header_and_still_hide_a_real_header(self) -> None:
        self.readable("grep 'Authorization:' access.log", "access.log")
        # Even in a search, a scheme and operand still meet the base
        # header rule. Do not create a filename exemption.
        raw = "grep Authorization: Bearer access.log"
        self.assertFalse(records._lex(records._cue_view(raw), []))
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
                self.assertTrue(hidden(" ".join(records.mask_words(words)), parts))
                for echo in (*parts, body):
                    self.assertTrue(
                        hidden(records.scrub_values(echo, records.masked_values(words)), parts)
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
            values = records.masked_values(words)
            for shown in (
                records.redact_secrets(raw),
                " ".join(records.mask_words(words)),
                records.scrub_values(body, values),
                records.scrub_values(a + "," + b, values),
            ):
                self.assertTrue(hidden(shown, (a, b)))

        # A middle value must end before the following cue, even if
        # the decoded comma also belongs to the enclosing operand.
        gap = "%252C"
        bodies = [gap.join((a + str(i), b + str(i))) for i in range(4)]
        values = records.masked_values(["cmd", gap.join(cue + body for body in bodies)])
        for body in bodies:
            for echo in (body, body.replace(gap, ",")):
                self.assertTrue(hidden(records.scrub_values(echo, values), (a, b)))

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
                values = records.masked_values(raw.split())
                self.assertTrue(hidden(records.redact_secrets(raw), parts))
                self.assertTrue(hidden(records.scrub_values(plant, values), parts))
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
            patch.object(recognition, "_recognize", wraps=records._recognize) as scan,
            patch.object(word_masks, "_recognize", scan),
        ):
            result = records.Redactions()
            for shown in (
                records.redact_secrets(raw, results=result),
                records.redact_clip(raw, 4096, results=result),
                records.safe_text(raw, 4096, results=result),
                records.mask_prose(raw, results=result),
                direction_review(raw, 4096, results=result)[0],
                records.redact_output(raw, raw, results=result),
                " ".join(records.mask_words(words, results=result)),
                records.scrub_values(plant, records.masked_values(words, results=result)),
                project_context._command_line(words, results=result),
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
            for shown in (records.mask_prose(text), direction_review(text, 4096)[0]):
                self.assertTrue(shown == records.SECRET_MARKER)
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
                self.assertTrue(shown == records.SECRET_MARKER)

    def test_unfinished_attributes_and_plain_mentions(self) -> None:
        _, value, parts = spelling("b00000")
        for tag, gap in itertools.product(("<a ", "<code "), (" ", " disabled ")):
            for attr in ("title=", "data-value = ", 'title="'):
                self.refused(tag + attr + value + gap + "<i>ready</i>")
            self.refused(tag + "<i>ready</i>")
            self.readable(tag + "mentioned here. password " + value, parts)
        table = "<b>Ready</b>" + "<tr><td>name</td></tr>" * 900
        self.assertTrue(records.redact_secrets(table) == table)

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
                records.redact_secrets(text),
                records.safe_text(text, len(text)),
                records.mask_prose(text),
            ):
                self.assertTrue(hidden(shown, parts))
                self.assertTrue(shown.startswith("Opening.") and shown.endswith(" Next sentence."))
            self.assertTrue(hidden(records.redact_clip(text, len(prefix) + 5), parts))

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
        self.assertTrue(records.redact_secrets(text) == text)

    def test_a_reader_can_open_many_tagged_sentences_promptly(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        _, value, parts = spelling("b00000")
        unit = "<b>Ready</b> <i>now</i>. "
        tail = " pass<code>word=" + value + " Done."
        for clean in (records.redact_secrets, records.mask_prose):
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
                    self.assertTrue(records.SECRET_MARKER not in shown)
                    if name != "echo":
                        self.assertTrue(raw in shown)

    def test_split_operands_remain_private_beside_prose(self) -> None:
        parts = ("Orch" + "id", "Riv" + "er", "Bir" + "ch")
        for gap in ("%2C", "%252C", "&#59;", r"\u0026", "%20"):
            for cue in ("password=", "secret: ", "pa&#115;sword="):
                raw = cue + gap.join(parts)
                self.assertTrue(hidden(records.redact_secrets(raw), parts))

    def test_adjacent_escapes_examples_and_overlapping_operands(self) -> None:
        _, value, parts = spelling("b00000")
        example = "Authorization: Bearer '%3Ctoken%3E'"
        for prefix in (r"\ud800\u0041", "%ED%A0%80%41", "a" + "\u0315\u0300" * 128, example):
            for cue in ("tok&#101;n=", "Authorization&#58;\nToken\n"):
                body = "Orch" + "id%252C" + value
                shown = records.redact_secrets(prefix + " " + cue + body + " Done.")
                self.assertTrue(prefix in shown and hidden(shown, parts) and "Done." in shown)
        for count in (16, 32):
            raw = ("password%3D" + value + "%252C") * count + " Done."
            self.assertTrue(hidden(records.redact_secrets(raw), parts))
        for sep, decoded in (("%2C", ","), ("%252C", ",")):
            words = ["cmd", "password%3D" + sep.join(parts)]
            for echo in (sep.join(parts), decoded.join(parts)):
                self.assertTrue(
                    hidden(records.scrub_values(echo, records.masked_values(words)), parts)
                )
        for colon in (":", "%253A"):
            body = "+".join(parts)
            raw = "Au%74horization" + colon + " Custom " + body
            self.assertTrue(hidden(records.redact_secrets(raw), parts))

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
                prose = records.mask_prose(records.protect_header_sentence(raw), direction=True)
                for _ in range(2):
                    prose = " ".join(records.safe_text(prose, 4096, expanded=False).split())
                    self.assertTrue(body not in prose)

    def test_overlapping_echoes_hide_both_ends_in_either_order(self) -> None:
        _, _, parts = spelling("b00000")
        for sequence in (parts, parts[::-1]):
            left, right = "!".join(sequence[:2]), "!".join(sequence[1:])
            for old, new in ((left, right), (right, left)):
                words = ["cmd", "--token", old, "password%3D" + new]
                values: list[str] = records.masked_values(words)
                self.assertTrue(old in values and new in values)
                self.assertTrue(
                    hidden(records.redact_title(words, records.mask_words(words), 4096), parts)
                )
                for show in (records.scrub_values, project_context._scrubbed_tail):
                    result = show("Before " + "!".join(sequence) + " Done.", values)
                    self.assertTrue(hidden(result, parts))
                    self.assertTrue("Before" in result and "Done." in result)
        for size in (64, 128):
            echo = "!".join(parts * size)
            values = ["!".join(pair) for pair in itertools.pairwise((*parts, parts[0]))]
            self.assertTrue(hidden(records.scrub_values(echo, values), parts))

    def test_colour_boundaries_survive_competing_registrations(self) -> None:
        _, value, parts = spelling("b00000")
        for escape in (chr(27) + "[32m", chr(155) + "31m"):
            for other in ("m" + value, escape.join(spelling("422222")[2])):
                words = ["cmd", "--token", value, "password%3D" + other]
                values = records.masked_values(words)
                self.assertTrue(value in values and other in values)
                for prefix in ("", escape):
                    echo = "Before " + prefix + value + chr(27) + "[0m Done."
                    for show in (records.scrub_values, project_context._scrubbed_tail):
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
            self.assertTrue(records.redact_secrets(edge).startswith(records.redact_secrets(short)))
            self.assertTrue(records.redact_secrets(edge + " ").startswith("Start."))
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
            answers = dict.fromkeys(SURFACES[:6], records.SECRET_MARKER)
            answers[name] = "Opening. " + records.SECRET_MARKER + parts[1][:5] + " Closing."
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
        self.assertEqual(9, report.call_count)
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
        self.assertFalse(hidden(records.SECRET_MARKER + parts[1], parts))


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
    return records.SECRET_MARKER in shown and not any(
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
