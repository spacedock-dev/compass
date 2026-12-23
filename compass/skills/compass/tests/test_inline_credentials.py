"""Inline markup cannot carry a recognized credential past the shared filter."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from compass_runtime import (
    claude_data,
    message_events,
    prompt_words,
    reading_ledger,
    reading_prompt,
    record_text,
    semantic_facts,
    semantic_history,
)
from compass_runtime.config import build_runtime_config
from compass_runtime.redaction import patterns, prose, rows
from compass_runtime.state import build_runtime_state

from . import test_direction_windows as direction_tests
from . import test_newest_final_words as final_tests
from .redaction_surfaces import render_text
from .test_claude_checks import SHORT
from .test_redaction_corpus import hidden, spelling

KEY = "AKIAIOSFODNN7EXAMPLE"  # documented, nonfunctional AWS example
SPLITS = (
    "AKIAIOSFODNN7<em>EXAMPLE",
    "AK<em>IAIOSFODNN7EXAMPLE",
    "AKIAIOSFODNN7</em>EXAMPLE",
    'AKIA<SPAN title="format > only">IOSFODNN7</SPAN>EXAMPLE',
    "AKIA<b><i>IOSFODNN7</i></b>EXAMPLE",
    "AKIA<em/>IOSFODNN7EXAMPLE",
)


def command(words: str) -> str:
    return (
        "<command-message>review</command-message>\n"
        "<command-name>/review</command-name>\n"
        f"<command-args>{words}</command-args>"
    )


class InlineCredentialsStayMasked(unittest.TestCase):
    def test_readers_never_see_the_end_of_a_nested_or_unfinished_attribute(self) -> None:
        _, plant, parts = spelling("b00000")
        start = '<a title="'
        cue = "password" + " " + parts[0]
        rest = "".join(parts[1:])
        for value in (
            "<a title=" + plant + " <i>ready</i>",
            "<a <i>ready</i>",
            start + cue + "<i>" + rest + '">',
            start + cue + "<i" + rest,
            start + cue + "<!-- example -->" + rest + '">',
            start + cue + "<" + rest,
            start + "foo <script> " + plant,
            "<a title=" + chr(10) + chr(34) + plant,
        ):
            for at_start in (True, False):
                pad = " ordinary words " * 1100
                text = "<b> " + (value + pad if at_start else pad + value) + " Done."
                for name, shown in render_text(text, len(text) * 2).items():
                    with self.subTest(surface=name, at_start=at_start):
                        self.assertTrue(hidden(shown, parts))
                        self.assertTrue(shown == patterns.SECRET_MARKER)

    def test_readers_never_see_a_value_inside_a_completed_long_message_attribute(self) -> None:
        body = "Orchid" + "River" + str(987654)
        for separator in (" ", "%3D"):
            tag = '<a title="' + "password" + separator + body + '">'
            text = "Before. " + tag + " ordinary words" * 1200 + " After."
            shown = rows.redact_secrets(text)
            self.assertTrue(patterns.SECRET_MARKER in shown and body not in shown)

    def test_readers_keep_a_split_cue_private_across_single_quoted_angles(self) -> None:
        body = "Orchid" + "River" + str(987654)
        for angle in ("<", ">"):
            tag = f"<a title='a {angle} b'>"
            text = "Before. pass" + tag + "word=" + body + " After."
            shown = rows.redact_secrets(text)
            self.assertTrue(shown.startswith("Before.") and shown.endswith(" After."))
            self.assertTrue(patterns.SECRET_MARKER in shown and body not in shown)

    def setUp(self) -> None:
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root = Path(home.name)
        self.config = build_runtime_config(
            environ={"HOME": home.name, "COMPASS_HOME": str(self.root / "state")},
            platform_name="linux",
            os_name="posix",
            launcher_path=self.root / "server.py",
        )

    def assert_masked(self, value: str) -> None:
        self.assertIn(patterns.SECRET_MARKER, value)
        self.assertNotIn("EXAMPLE", value)
        self.assertNotIn(KEY, re.sub(r"\s|<[^>]*>", "", value))

    def event(self, text: str) -> dict[str, Any]:
        event = message_events._instruction_event(
            self.config,
            {
                "type": "user",
                "timestamp": "2026-10-01T12:00:00Z",
                "uuid": "owned-placeholder",
                "message": {"role": "user", "content": [{"type": "text", "text": text}]},
            },
            "claude",
            "owned-session",
        )
        assert event is not None
        return event

    def collector_title(self, text: str) -> str | None:
        path = self.root / "owned-collector.jsonl"
        path.write_text(
            json.dumps(
                {
                    "type": "user",
                    "timestamp": "2026-10-01T12:00:00Z",
                    "uuid": "owned-placeholder",
                    "message": {"role": "user", "content": [{"type": "text", "text": text}]},
                }
            )
            + "\n",
            encoding="utf-8",
        )
        state = build_runtime_state(self.config, started=0)
        return claude_data.session_title(self.config, state, str(path))

    def test_complete_command_cues_keep_arguments_and_do_not_create_a_cut(self) -> None:
        for cue, expected in (
            ("DB_KEY=staging", "DB_KEY=…REDACTED"),
            ("secret=staging", "secret=staging"),
            ("the token: next", "the token: next"),
        ):
            for trailing in ("", " "):
                with self.subTest(cue=cue, trailing=bool(trailing)):
                    raw = command("note " + cue + trailing)
                    wanted = "/review note " + expected
                    self.assertEqual(wanted, prompt_words.prompt_title(self.config, raw, 200))
                    self.assertEqual(wanted, prompt_words.command_direction(self.config, raw))

    def test_the_file_collector_keeps_complete_arguments_and_masks_credentials(self) -> None:
        for cue, expected in (
            ("DB_KEY=staging", "DB_KEY=…REDACTED"),
            ("secret=staging", "secret=staging"),
            ("the token: next", "the token: next"),
        ):
            for wrapped in (False, True):
                with self.subTest(cue=cue, wrapped=wrapped):
                    raw = "note " + cue
                    self.assertEqual(
                        ("/review " if wrapped else "") + "note " + expected,
                        self.collector_title(command(raw) if wrapped else raw),
                    )
        for split in SPLITS:
            with self.subTest(split=split):
                title = self.collector_title(command("rotate " + split + " today"))
                assert title is not None
                self.assert_masked(title)

    def test_readers_keep_the_opening_after_controls_or_line_breaks_are_removed(self) -> None:
        for gap in ("\r\n", "\u200b" * 2):
            text = ("Opening. <b> " + "ordinary words " * 1100)[:16383] + gap
            for shown in (prose.mask_prose(text), rows.safe_text(text, len(text))):
                with self.subTest():
                    self.assertTrue(shown.startswith("Opening. <b>"))

    def test_a_reader_sees_a_tagged_reply_across_the_old_scan_limit(self) -> None:
        opening = "The tests passed."
        for tag in ("<b>", "<a ", "<code>", "<i>"):
            for size in (16384, 16385):
                text = (opening + " ordinary words" * 1200)[: size - len(tag) - 6] + tag + " Done."
                for shown in (
                    rows.redact_secrets(text),
                    rows.redact_clip(text, 256),
                    rows.safe_text(text, 256),
                    prose.mask_prose(text),
                ):
                    self.assertTrue(shown.startswith(opening))
                self.assertTrue(rows.redact_secrets(text).endswith(" Done."))
        event = message_events._agent_message_event(
            self.config,
            {
                "type": "assistant",
                "timestamp": "2026-10-01T12:00:00Z",
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "text", "text": opening + " ordinary words" * 1500 + " <b> Done."}
                    ],
                },
            },
            "claude",
            "owned-session",
        )
        assert event is not None
        self.assertTrue(event[record_text.AGENT_WORDS_FIELD].startswith(opening))
        page = message_events.for_page({"events": [event]})["events"][0]
        self.assertNotIn(record_text.AGENT_WORDS_FIELD, page)
        self.assertTrue(page["title"].startswith(opening))

    def test_a_reader_keeps_the_words_around_a_long_split_value_and_attribute(self) -> None:
        body = "Orchid" + "River" + str(123456)
        prefix = "Release notes. "
        for insert in ("<b>", '<a title="a > b">', "<!-- <code> -->", "<i>\u200b"):
            split = "pass" + insert + "word=" + body
            attribute = '<code title="password=' + body + '">'
            value = prefix + split + " ordinary words " * 950 + attribute + " Done."
            for shown in (
                rows.redact_secrets(value),
                rows.safe_text(value, len(value)),
                prose.mask_prose(value),
                rows.redact_clip(value, len(value)),
            ):
                self.assertTrue(shown.startswith(prefix) and shown.endswith(" Done."))
                self.assertTrue(body not in shown)
                self.assertGreaterEqual(shown.count(patterns.SECRET_MARKER), 2)
            self.assertTrue(body[:6] not in rows.redact_clip(value, len(prefix + split) - 2))

    def test_a_reader_keeps_complete_tagged_command_arguments(self) -> None:
        raw = command("note <em>" + "harmless " * 2000 + "</em>")
        self.assertTrue(str(prompt_words.prompt_title(self.config, raw)).startswith("/review note"))
        self.assertEqual(
            prompt_words.command_direction(self.config, raw),
            "/review note <em>" + "harmless " * 2000 + "</em>",
        )

    def test_a_complete_direction_keeps_every_value_when_masking_expands_the_words(self) -> None:
        words = " ".join(["pwd=abc"] * 40)
        expected = "/review " + " ".join(["pwd=…REDACTED"] * 40)
        for trailing in ("", " "):
            with self.subTest(trailing=bool(trailing)):
                raw = command(words + trailing)
                self.assertFalse(prompt_words.command_cut(raw))
                self.assertEqual(expected, prompt_words.command_direction(self.config, raw))
                self.assertEqual(expected, prompt_words.prompt_title(self.config, raw, limit=None))
                title = prompt_words.prompt_title(self.config, raw)
                assert title is not None
                self.assertLessEqual(len(title), 81)

    def test_a_genuine_cut_and_already_premasked_cut_remain_honestly_cut(self) -> None:
        raw = command("note secret=staging").removesuffix("</command-args>")
        self.assertEqual(
            "/review note secret=staging…", prompt_words.command_direction(self.config, raw)
        )
        premasked = rows.redact_secrets(command("note secret=staging"))
        self.assertTrue(prompt_words.command_cut(premasked))
        self.assertEqual(
            "/review note secret=…REDACTED…",
            prompt_words.command_direction(self.config, premasked),
        )

    def test_command_argument_rendering_still_clips_and_preserves_control_classification(
        self,
    ) -> None:
        raw = command("ordinary words " * 30)
        title = prompt_words.prompt_title(self.config, raw, 30)
        assert title is not None
        self.assertLessEqual(len(title), 31)
        self.assertTrue(title.startswith("/review ordinary words"))
        self.assertFalse(prompt_words.harness_control_prompt(self.config, raw))
        local = raw.replace("<command-message>review</command-message>\n", "")
        self.assertTrue(prompt_words.harness_control_prompt(self.config, local))
        self.assertEqual("", prompt_words.command_direction(self.config, local))

    def test_inline_shapes_are_masked_before_hint_matching_and_clipping(self) -> None:
        for split in SPLITS:
            with self.subTest(shape=split):
                raw = f"rotate {split} today"
                self.assert_masked(rows.redact_secrets(raw))
                self.assert_masked(rows.safe_text(raw, 18))
                self.assert_masked(prose.mask_prose(raw))

    def test_ordinary_and_command_event_page_history_and_prompt_are_masked(self) -> None:
        for split in SPLITS:
            for wrapped in (False, True):
                with self.subTest(shape=split, wrapped=wrapped):
                    words = f"rotate {split} today"
                    event = self.event(command(words) if wrapped else words)
                    self.assert_masked(event["title"])
                    self.assert_masked(event["reader_words"])
                    fact = semantic_facts._semantic_fact_from_event(
                        event, "steer", "user_message", ""
                    )
                    page = message_events.for_page(
                        {"events": [event], "semantic": {"facts": [fact]}}
                    )
                    self.assert_masked(json.dumps(page, ensure_ascii=False))
                    history = {"v": 1, "projects": {"owned": {"events": [event], "facts": [fact]}}}
                    self.assertTrue(semantic_history._write(self.config, history))
                    stored = json.loads(Path(semantic_history.store_path(self.config)).read_text())
                    self.assert_masked(json.dumps(stored, ensure_ascii=False))
                    ledger = reading_ledger.build_ledger([fact], "claude", "owned-session")
                    prompt, selection = reading_prompt.build_prompt(
                        ledger, goal="Rotate credentials", max_bytes=16384
                    )
                    self.assertEqual(1, len(selection.entries))
                    self.assert_masked(prompt)

    def test_command_tags_do_not_separate_the_key_before_redaction(self) -> None:
        for split in SPLITS:
            with self.subTest(shape=split):
                raw = command(f"rotate {split} today")
                title = prompt_words.prompt_title(self.config, raw, 200)
                direction = prompt_words.command_direction(self.config, raw)
                assert title is not None and direction is not None
                self.assert_masked(title)
                self.assert_masked(direction)

    def test_cut_command_arguments_mask_seen_credentials_before_tag_spacing(self) -> None:
        words = f"rotate {SPLITS[0]} today"
        for raw in (
            command(words).removesuffix("</command-args>"),
            command(words + " harmless trailer" * 200),
        ):
            with self.subTest(raw_chars=len(raw)):
                direction = prompt_words.command_direction(self.config, raw)
                assert direction is not None
                self.assert_masked(direction)
                self.assert_masked(record_text._message_words(self.config, raw, "claude"))
                event = self.event(raw)
                self.assert_masked(event["title"])
                self.assert_masked(event["reader_words"])
                fact = semantic_facts._semantic_fact_from_event(event, "steer", "user_message", "")
                ledger = reading_ledger.build_ledger([fact], "claude", "owned-session")
                prompt, selection = reading_prompt.build_prompt(
                    ledger, goal="Rotate credentials", max_bytes=16384
                )
                self.assertEqual(1, len(selection.entries))
                self.assert_masked(prompt)

    def test_a_split_cue_is_masked_and_other_markup_is_preserved(self) -> None:
        value = 'keep <em>retry</em>; DB_PASS<strong>WORD</strong>="fixture-password-9"'
        masked = rows.redact_secrets(value)
        self.assertIn("keep <em>retry</em>", masked)
        self.assertIn(patterns.SECRET_MARKER, masked)
        self.assertNotIn("fixture-password-9", masked)
        self.assertEqual(masked, rows.redact_secrets(masked))

    def test_credentials_in_attributes_are_not_hidden_from_the_raw_scan(self) -> None:
        value = f'<span title="{KEY}">keep retry</span>'
        self.assert_masked(rows.redact_secrets(value))

    def test_formatting_after_a_credential_is_preserved(self) -> None:
        value = f"rotate {KEY}<em> then retry</em>"
        self.assertEqual("rotate AKIA…REDACTED<em> then retry</em>", rows.redact_secrets(value))

    def test_real_word_boundaries_and_plain_prose_are_preserved(self) -> None:
        for value in (
            "AKIAIOSFODNN7 <em>EXAMPLE</em>",
            "AKIAIOSFODNN7\n<em>EXAMPLE</em>",
            "keep <em>retry</em> bounded",
            "compare a<b>c and x < 3",
            "clone https://someone@github.com/o/r.git",
            "PASSWORD=os.environ",
        ):
            with self.subTest(value=value):
                self.assertEqual(value, rows.redact_secrets(value))

    def test_a_reader_sees_the_words_beside_a_split_key_in_a_long_message(self) -> None:
        value = "ordinary words " * 2000 + f"rotate {SPLITS[0]} today"
        self.assertTrue(rows.redact_secrets(value).endswith("rotate AKIA…REDACTED today"))
        plain = "ordinary words " * 2000
        self.assertEqual(plain, rows.redact_secrets(plain))

    def test_an_oversized_unfinished_attribute_is_refused_in_an_owned_process(self) -> None:
        script = (
            "from compass_runtime.redaction import patterns, rows; "
            "value=\"<em title='\"+'x'*1000000; "
            "assert rows.redact_secrets(value)==patterns.SECRET_MARKER"
        )
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=Path(__file__).parents[1],
            capture_output=True,
            timeout=5,
            check=False,
        )
        self.assertEqual(0, result.returncode, result.stderr.decode())


class RestoringAnInlineCredentialFinal(final_tests._Source):
    def test_the_actual_whole_final_lookup_and_prompt_mask_beyond_the_excerpt(self) -> None:
        words = final_tests.long_text(25) + f" Rotate {SPLITS[0]} today."
        self.write([final_tests.record("u1", 1, words)])
        ledger = self.ledger()
        found = self.look(ledger)
        self.assertEqual("whole", found["outcome"])
        self.assertIn(patterns.SECRET_MARKER, found["words"])
        self.assertNotIn("EXAMPLE", found["words"])
        prompt, selected = reading_prompt.build_prompt(
            ledger,
            goal="Rotate credentials",
            max_bytes=16384,
            final_lookup=self.look,
        )
        self.assertEqual("whole", selected.newest_final)
        self.assertIn(patterns.SECRET_MARKER, prompt)
        self.assertNotIn("EXAMPLE", prompt)


class OpeningAnInlineCredentialDirection(direction_tests.TheServerVerifiesAnExplicitDirection):
    def test_the_actual_direction_route_returns_masked_whole_words(self) -> None:
        for wrapped in (False, True):
            with self.subTest(wrapped=wrapped):
                words = f"rotate {SPLITS[0]} today"
                self.session.prompt(command(words) if wrapped else words)
                self.session.save(self.path)
                selected = max(
                    (fact for fact in self.facts() if fact["type"] == "user_message"),
                    key=lambda fact: fact["at"],
                )
                with self.serving() as port:
                    opened = self.request(
                        port,
                        "/api/direction",
                        {"harness": "claude", "sid": SHORT, "fact_id": selected["fact_id"]},
                    )
                self.assertIs(True, opened["ok"])
                self.assertIn(patterns.SECRET_MARKER, opened["text"])
                self.assertNotIn("EXAMPLE", opened["text"])
                self.assertIn(patterns.SECRET_MARKER, opened["goal_choice"]["text"])
