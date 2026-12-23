"""Source intervals and publication through the shared credential filter."""

from __future__ import annotations

import sys
import time
import tracemalloc
import unicodedata
import unittest
from typing import Literal
from unittest.mock import patch

from compass_runtime import (
    check_results,
    value_scrub,
)
from compass_runtime.redaction import patterns, prose, recognition, recognizers, rows
from compass_runtime.redaction import spans as redaction_spans
from compass_runtime.redaction import view as cue_view
from compass_runtime.redaction import words as redaction_words
from compass_runtime.redaction.spans import _marked_view, _secret_span, _SecretSpan

from .redaction_surfaces import render, render_text
from .test_redaction_corpus import compare, hidden, sample, spelling, verdict


class ReaderOffsets(unittest.TestCase):
    def test_overlaps_cannot_restore_either_end_of_a_rewrite(self) -> None:
        _, value, parts = spelling("b00000")
        prefix = "Before <b>".ljust(16385)
        raw = prefix + value + " scheme body suffix " + value + " After"
        first, last = raw.index(value), raw.rindex(value) + len(value)
        start = raw.index("body")
        rewrite = _SecretSpan(first, last, "label ", " end", start, start + 4, True)
        for word in ("scheme", "suffix"):
            at = raw.index(word)
            body = _secret_span(at, at + len(word), patterns.SECRET_MARKER)
            view, _, project = _marked_view(raw, [rewrite, body])
            self.assertTrue(hidden(view, parts))
            self.assertEqual(project(len(prefix), len(view) - 6), (first, last))

    def test_malformed_neighbours_do_not_consume_a_valid_escape(self) -> None:
        for raw, expected in ((r"\ud800\u0041", r"\ud800" + "A"), ("%ED%A0%80%41", "%ED%A0%80A")):
            self.assertTrue(cue_view._cue_view(raw).text == expected)

    def test_short_fragments_keep_the_escaped_tail_in_both_grammars(self) -> None:
        tail = "Riv" + "er" + str(0) * 6
        for cue in ("tok&#101;n=", "Authorization&#58;\nToken\n"):
            raw = "Before. " + cue + "Orch" + "id%252C" + tail + " Done."
            self.assertTrue(tail not in rows.redact_secrets(raw))

    def test_changed_cue_keeps_an_untouched_example_and_registers_decoded_echo(self) -> None:
        _, value, parts = spelling("b00000")
        for example in (
            "Authorization: Bearer '%3Ctoken%3E'",
            "Authorization: Bearer &lt;token&gt;",
        ):
            shown = rows.redact_secrets(example + " pa%73sword=" + value)
            self.assertTrue(example in shown and hidden(shown, parts))
        values = redaction_words.masked_values(["cmd", "password%3D" + "%252C".join(parts)])
        self.assertTrue(hidden(value_scrub.scrub_values(",".join(parts), values), parts))

    def test_only_a_percent_colon_makes_the_header_a_form(self) -> None:
        _, value, _ = spelling("b00000")
        for colon, join in ((":", "+"), ("%253A", " ")):
            view = cue_view._cue_view("Au%74horization" + colon + "Custom+" + value)
            with patch.object(
                recognition, "_secret_matches", wraps=recognizers._secret_matches
            ) as scan:
                recognition._discover_cues(view, [])
            self.assertTrue(scan.call_args.args[0] == "Authorization:Custom" + join + value)

    def test_combining_classes_are_ordered_before_bulk_normalization(self) -> None:
        normalize = unicodedata.normalize

        def checked(form: Literal["NFC", "NFD", "NFKC", "NFKD"], word: str) -> str:
            if form == "NFKC" and len(word) > 64:
                self.assertFalse("\u0315\u0300" in word)
            return normalize(form, word)

        for size in (256, 512):
            with patch.object(unicodedata, "normalize", checked):
                view = cue_view._cue_view("a" + "\u0315\u0300" * size)
            self.assertTrue(view.text == "à" + "\u0300" * (size - 1) + "\u0315" * size)

    def test_matcher_walks_each_overlapping_suffix_in_bounded_work(self) -> None:
        _, value, _ = spelling("b00000")

        class Count(cue_view._CueView):
            visits = 0

            def escaped_delimiter(self, at: int) -> bool:
                self.visits += 1
                return super().escaped_delimiter(at)

        for size in (32, 64):
            with patch.object(cue_view, "_CueView", Count):
                view = cue_view._cue_view(("password%3D" + value + "%2C") * size + " Done.")
                recognition._discover_cues(view, [])
                self.assertTrue(isinstance(view, Count) and 0 < view.visits <= 6 * size)

    def test_a_reader_keeps_the_exact_source_around_each_changed_unit(self) -> None:
        for source, logical in (
            ("%25E2%2582%25AC", "€"),
            ("&amp;#58;", ":"),
            (r"\u005cu0041", "A"),
            (r"%5Cu0041", "A"),
            (r"\u0026colon;", ":"),
            (r"\ud83d\ude00", "😀"),
            ("&fjlig;", "fj"),
            ("&#x1f600;", "😀"),
            ("\ufb03", "ffi"),
            ("e\u0301", "é"),
            ("\u1100\u1161\u11a8", "각"),
            ("a\u0315\u0300", "à\u0315"),
            ("I\u0307", "i"),
            ("\u0131", "i"),
        ):
            prefix = "👩\u200d💻 " + "\u200b"
            raw = prefix + source + "<b>!"
            view = cue_view._cue_view(raw)
            self.assertTrue(view.text == "👩💻 " + logical + "!")
            for i in range(3, 3 + len(logical)):
                start, end = view.interval(i, i + 1)
                self.assertTrue(raw[start:end] == source)
            self.assertTrue(view.interval(0, len(view.text)) == (0, len(raw)))

    def test_a_reader_keeps_malformed_and_deeper_escapes_literal(self) -> None:
        for raw in (
            "%E2%82",
            "%FF",
            "%XY",
            r"\ud800",
            r"\udfff",
            r"\uzzzz",
            "&bogus;",
            "&#0;",
            "&#xD800;",
            "&#999999999999;",
            "C++",
        ):
            self.assertTrue(cue_view._cue_view(raw).text is raw)
        self.assertTrue(cue_view._cue_view("%25253A").text == "%3A")

    def test_a_reader_can_cross_hidden_runs_without_losing_line_evidence(self) -> None:
        for gap in ("\r\n", *"\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029", "%0D%0A"):
            raw = "p\x01a\u3164s<!--x-->s" + gap + "word"
            view = cue_view._cue_view(raw)
            self.assertTrue(view.text == "pass\nword")
            self.assertTrue(
                [raw[a:b] for a, b in view.events()] == ["\x01", "\u3164", "<!--x-->", gap]
            )
            self.assertTrue(view.interval(4, 5) == (raw.index(gap), len(raw) - 4))
        raw = "ordinary words " * 4096
        self.assertTrue(cue_view._cue_view(raw).text is raw)


class ReaderWork(unittest.TestCase):
    REAL_TIME_TESTS = True

    def test_a_reader_can_open_dense_edits_and_broken_references_promptly(self) -> None:
        if sys.gettrace() or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        for unit in (
            "a\u200b",
            "\u0315\u0300",
            "&#" + "9" * 40,
            "<a '",
            "<i><!--x-->\x85",
            "token%3Dtoken ",
        ):
            elapsed = []
            peaks = []
            for n in (1024, 2048):
                raw = unit * n + " Done."
                start = time.process_time()
                view = cue_view._cue_view(raw)
                self.assertTrue(view.text.endswith(" Done."))
                elapsed.append(time.process_time() - start)
                tracemalloc.start()
                try:
                    cue_view._cue_view(raw)
                    peaks.append(tracemalloc.get_traced_memory()[1])
                finally:
                    tracemalloc.stop()
            self.assertLess(elapsed[1], 3 * elapsed[0] + 0.1)
            self.assertLess(peaks[1], 3 * peaks[0] + 32768)

    def test_a_reader_can_share_overlapping_encoded_values_without_copying_every_tail(self) -> None:
        _, plant, parts = spelling("b00000")
        for count in (64, 128):
            raw = ("password%3D" + plant + "%2C") * count + " Done."
            echoes: list[tuple[str, str]] = []
            spans = recognition._cue_matches(raw, inner=echoes)
            self.assertTrue(hidden(redaction_spans._write_marked(raw, spans), parts))
            self.assertTrue(rows.redact_secrets(raw).endswith(" Done."))
            self.assertTrue(
                hidden(
                    value_scrub.scrub_values(plant, redaction_words.masked_values(["cmd", raw])),
                    parts,
                )
            )
            self.assertLess(sum(len(word) for word, _ in echoes), 4 * len(raw))
            self.assertLess(sum(s.body_last - s.body_first for s in spans), 4 * len(raw))


def wide(word: str) -> str:
    return "".join(chr(ord(letter) + 0xFEE0) for letter in word)


class ReaderPublication(unittest.TestCase):
    def test_a_reader_can_share_nested_and_wide_cues_on_every_surface(self) -> None:
        _, plant, parts = spelling("b00000")
        for prefix in (
            "Authorization%253A%2520Custom%2520",
            "Authorization%253A+Custom+",
            "Authorization&amp;#58; Custom ",
            r"Authoriz\u005cu0061tion: Custom ",
            r"Authoriz%5Cu0061tion: Custom ",
            "Authoriz&#97;tion: Custom ",
            wide("Authorization") + ": Custom ",
            wide("--token") + " ",
            "Authorization" + wide(":") + " Custom ",
            "tok%65n=",
            "to\u3164ken=",
            r"Authoriz\u0061tion:\r\nCustom ",
            r"\u002d\u002dtoken ",
            "%2D%2Dtoken ",
            "--paßword ",
            "AuthorI\u0307zation: Custom ",
        ):
            raw = "Before. " + prefix + plant + " Done."
            # The output cache key does not include the recognizer.
            with (
                patch.object(check_results, "_scrubbed_tails", check_results._TailCache(1)),
                patch.object(recognition, "_cue_matches", return_value=[]),
                patch.object(prose, "_cue_matches", return_value=[]),
            ):
                previous = render(raw, plant)
            self.check_surfaces(raw, plant, parts)
            for name, shown in render(raw, plant).items():
                self.assertFalse(hidden(previous[name], parts) and not hidden(shown, parts))

    def check_surfaces(self, raw: str, plant: str, parts: tuple[str, ...]) -> None:
        for name, shown in render(raw, plant).items():
            with self.subTest(surface=name):
                self.assertTrue(hidden(shown, parts))
                if name != "echo":
                    self.assertTrue("Before." in shown and "Done." in shown)
        words = ["cmd", raw]
        self.assertTrue(hidden(" ".join(redaction_words.mask_words(words)), parts))
        self.assertTrue(
            hidden(value_scrub.scrub_values(plant, redaction_words.masked_values(words)), parts)
        )

    def test_a_reader_keeps_punctuation_and_joined_words_up_to_a_cut(self) -> None:
        _, _, parts = spelling("b00000")
        prefix = "👩\u200d💻 a\u200cb e\u0301 \ufb03 "
        prefix += "paß\u200bword&#61;<b>"
        tail = "</b>, Done."
        for sep in ("%252C", "&#59;", r"\u0026", "%20"):
            body = sep.join(parts)
            raw = prefix + body + tail
            expected = prefix + patterns.SECRET_MARKER + tail
            self.assertTrue(rows.redact_secrets(raw) == expected)
            self.assertTrue(rows.redact_secrets(expected) == expected)
            self.assertTrue(
                rows.redact_clip(raw, len(prefix) + 3) == prefix + patterns.SECRET_MARKER
            )
            self.assertTrue(
                rows.redact_clip(raw, len(prefix) + len(body) - 1)
                == expected[: len(prefix) + len(body) - 1]
            )
            self.check_surfaces("Before. " + raw, body, parts)

    def test_a_reader_keeps_a_wrapped_scheme_and_a_split_attribute_private_together(self) -> None:
        _, plant, parts = spelling("a00000")
        for gap in ("\r\n", "\x85", "\u2029", r"\u000a"):
            prefix = r"Authoriz\u0061tion: Custom" + gap
            self.assertTrue(rows.redact_secrets(prefix + plant) == prefix + patterns.SECRET_MARKER)
        short = "winter" + chr(115)
        tag = '<a title="pa&#115;sword=' + plant + '">'
        raw = "Before. Auth" + tag + r"oriz\u0061tion:" + "\x85" + "\uff23ustom " + short + " Done."
        for name, shown in render(raw, plant + " " + short).items():
            with self.subTest(surface=name):
                self.assertTrue(hidden(shown, parts) and short not in shown)
        self.assertTrue(rows.redact_secrets(raw).endswith(" Done."))

    def test_a_reader_keeps_both_sides_of_encoded_punctuation_in_one_mask(self) -> None:
        _, _, parts = spelling("b00000")
        parts = (parts[0][:6], *parts[1:])
        for cue in ("Authorization&#58; Custom ", "pa&#115;sword=", "password="):
            for sep in ("%252C", "&#59;", r"\u0026", "%20"):
                body = sep.join(parts)
                raw = "Before. " + cue + body + ", Done."
                self.check_surfaces(raw, body, parts)

    def test_a_reader_can_use_a_nested_scheme_and_keep_a_short_value_private(self) -> None:
        value = "winter" + chr(115)
        for scheme in (r"\u005cuff23ustom", "%25EF%25BC%25A3ustom", "&amp;#65315;ustom"):
            raw = "Before. Authorization: " + scheme + " " + value + " Done."
            for shown in render(raw, value).values():
                self.assertTrue(value not in shown and patterns.SECRET_MARKER in shown)

    def test_a_reader_gets_the_same_protection_for_an_encoded_join_after_a_wide_flag(self) -> None:
        _, plant, parts = spelling("b00000")
        for gap in (r"\u0020", "&Tab;", "%2520"):
            raw = "Before. " + wide("--token") + gap + plant + " Done."
            self.check_surfaces(raw, plant, parts)

    def test_a_reader_keeps_a_second_value_private_after_a_control_join(self) -> None:
        _, plant, parts = spelling("b00000")
        raw = "--token" + "\u200b" * 12 + "first" + str(71) + " " + wide("--token") + " " + plant
        self.assertTrue(hidden(prose.mask_prose(raw), parts))

    def test_a_reader_retains_every_mask_in_the_previous_spelling_sample(self) -> None:
        for case in sorted(sample()):
            # The output cache key does not include the recognizer.
            with (
                patch.object(check_results, "_scrubbed_tails", check_results._TailCache(1)),
                patch.object(recognition, "_cue_matches", return_value=[]),
                patch.object(prose, "_cue_matches", return_value=[]),
            ):
                previous = verdict(case)
            compare(case, previous, verdict(case))


class ReaderFormatting(unittest.TestCase):
    def test_a_reader_can_find_the_next_sentence_after_broken_formatting(self) -> None:
        _, plant, parts = spelling("b00000")
        for start in ("<a ", "<a title='", '<a title="', "<!--", "<i><!--x-->\u200b"):
            for count in (64, 128):
                raw = "Start. " + start * count + " Read this. pa<b>ssword=" + plant + " Done."
                shown = rows.redact_secrets(raw)
                self.assertTrue(hidden(shown, parts))
                self.assertTrue(" Read this." in shown and shown.endswith(" Done."))

    def test_a_reader_keeps_separate_values_private_before_across_and_after_a_tag(self) -> None:
        plants = [spelling(case)[1:] for case in ("a00000", "b11111", "422222")]
        lead = "Opening. " + wide("--token") + " " + plants[0][0]
        split = " pa&#115;<b>sword=" + plants[1][0]
        end = " " + wide("--token") + " " + plants[2][0] + " Closing."
        for size in (16384, 16385):
            raw = lead + split + (" ordinary words " * 1100)[: size - len(lead + split + end)] + end
            self.assertEqual(len(raw), size)
            shown = render_text(raw, size * 2)
            words = raw.split()
            echo = " ".join(value for value, _ in plants)
            for value in (
                *shown.values(),
                " ".join(redaction_words.mask_words(words)),
                value_scrub.scrub_values(echo, redaction_words.masked_values(words)),
            ):
                self.assertTrue(all(hidden(value, parts) for _, parts in plants))
            clipped = rows.redact_clip(raw, len(lead) - 3)
            self.assertTrue(hidden(clipped, plants[0][1]))
            for name in ("page", "row", "clip", "model"):
                self.assertTrue(
                    shown[name].startswith("Opening.") and shown[name].endswith(" Closing.")
                )
                self.assertGreaterEqual(shown[name].count(patterns.SECRET_MARKER), 3)
