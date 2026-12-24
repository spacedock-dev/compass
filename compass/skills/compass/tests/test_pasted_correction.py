"""A pasted Steer back correction is Compass's own words, whatever wraps it (DRC-4920).

Claude Code 2.1.305 stores a paste as the string `\\n\\n<pasted_content id="N">\\nTEXT\\n</pasted_content>\\n`
(a user record whose `message.content` is that string, with `origin.kind` `human`), so the digest of a
pasted correction never equalled the digest of the text the reader copied. The reader's next reading then
counted the correction as a new direction, offered it as a goal, quoted the wrapper, cited it under a
departure and dated the departure to the steer. These tests hold the five places that went wrong: the
strip itself, the digest match, what the page is shown, what a departure may cite, and the correction
Compass builds from a reading.

Every text here is placeholder prose; the shape is the one the recorded paste has.
"""

from __future__ import annotations

import json
import unittest
from typing import Any, ClassVar, cast
from unittest import mock

from compass_runtime import copied_corrections as copies
from compass_runtime import (
    correction,
    harness_prompts,
    message_events,
    project_context,
    reading_records,
    reading_rules,
    reading_wording,
    semantic_facts,
    transcript_words,
)

from .test_claims_and_adopted_goal import SID, _agent, _person, _Producer
from .test_claude_checks import SHORT, START
from .test_copied_corrections import COPIED, NOW, OWN, STORED, _App, _paste, _row, _Store
from .test_correction import DEPARTED, GOAL, fact, row_of, session_row
from .test_correction import reading as stored_reading

TAG_OPEN = '<pasted_content id="3">'
TAG_CLOSE = "</pasted_content>"


def wrapped(text: str, *, before: str = "", after: str = "") -> str:
    """What Claude Code 2.1.305 writes for a paste, with any text typed around it."""
    return f"{before}\n\n{TAG_OPEN}\n{text}\n{TAG_CLOSE}\n{after}"


class StripPasteWrapperTest(unittest.TestCase):
    def test_the_wrapper_comes_off_and_the_paste_stays(self) -> None:
        self.assertEqual(
            "Back to my goal: ship it.",
            harness_prompts.strip_paste_wrapper(wrapped("Back to my goal: ship it.")),
        )

    def test_a_paste_beside_typed_words_keeps_both(self) -> None:
        text = harness_prompts.strip_paste_wrapper(wrapped("pasted words", before="see this:"))
        self.assertEqual("see this:\n\n\npasted words", text)

    def test_any_id_and_more_than_one_paste_are_read(self) -> None:
        two = f'a <pasted_content id="12">\none\n{TAG_CLOSE} b <pasted_content id="13" name="x">\ntwo\n{TAG_CLOSE}'
        self.assertEqual("a \none\n b \ntwo", harness_prompts.strip_paste_wrapper(two))

    def test_text_with_no_wrapper_is_returned_trimmed_and_otherwise_unchanged(self) -> None:
        self.assertEqual("plain words", harness_prompts.strip_paste_wrapper("  plain words \n"))

    def test_another_tag_is_never_touched(self) -> None:
        other = "<pasted_contents>x</pasted_contents> and <pasted_content_x>y</pasted_content_x>"
        self.assertEqual(other, harness_prompts.strip_paste_wrapper(other))


class TheDigestSeesThroughTheWrapperTest(_Store):
    def register_and_paste(self, message: str) -> list[float]:
        self.register(now=START.timestamp() + self.session.seconds + 1)
        at = _paste(self.session, message)
        self.session.save(self.path)
        return [at]

    def test_a_correction_pasted_through_the_wrapper_is_recognised(self) -> None:
        at = self.register_and_paste(wrapped(STORED))
        self.assertEqual(at, [entry["at"] for entry in self.matched()])

    def test_the_copy_that_carries_crlf_and_a_tab_is_recognised_through_the_wrapper(self) -> None:
        # The wrapper does not change what the input box did to the paste (paste4678).
        self.register(COPIED, now=START.timestamp() + self.session.seconds + 1)
        at = _paste(self.session, wrapped(STORED))
        self.session.save(self.path)
        self.assertEqual([at], [entry["at"] for entry in self.matched()])

    def test_words_typed_around_the_paste_make_it_the_readers_own(self) -> None:
        self.register_and_paste(wrapped(STORED, before="Do this:"))
        self.assertEqual((), self.matched())
        self.register_and_paste(wrapped(STORED, after="and then stop."))
        self.assertEqual((), self.matched())

    def test_a_wrapped_edit_is_still_the_readers_own_words(self) -> None:
        self.register_and_paste(wrapped(STORED + " now"))
        self.assertEqual((), self.matched())

    def test_the_published_fact_never_carries_the_wrapper(self) -> None:
        self.register_and_paste(wrapped(STORED))
        found = [f for f in self.user_facts() if "pasted_content" in json.dumps(f)]
        self.assertEqual([], found)


class AWhitespaceOnlyEditIsStillTheCorrectionTest(_Store):
    def paste(self, text: str) -> list[float]:
        self.register(now=START.timestamp() + self.session.seconds + 1)
        at = _paste(self.session, text)
        self.session.save(self.path)
        return [at]

    def test_lines_joined_or_runs_of_spaces_widened_still_match(self) -> None:
        for label, edited in (
            ("joined", STORED.replace("\n", " ")),
            ("widened", STORED.replace(" ", "  ")),
            ("blank lines added", STORED.replace("\n", "\n\n")),
        ):
            with self.subTest(case=label):
                self.setUp()
                at = self.paste(wrapped(edited))
                self.assertEqual(at, [entry["at"] for entry in self.matched()])

    def test_a_changed_word_is_not_a_whitespace_edit(self) -> None:
        self.paste(wrapped(STORED.replace("lexer", "parser")))
        self.assertEqual((), self.matched())

    def test_whitespace_inside_a_word_is_a_different_word(self) -> None:
        self.paste(wrapped(STORED.replace("placeholder", "place holder")))
        self.assertEqual((), self.matched())

    def test_a_copy_stored_before_this_field_existed_still_matches_exactly(self) -> None:
        self.register(now=START.timestamp() + self.session.seconds + 1)
        stored = json.loads(self.config_store())
        for entry in stored["entries"]:
            for copy in entry["copies"]:
                del copy["folded"]
        self.write_store(stored)
        at = _paste(self.session, wrapped(STORED))
        self.session.save(self.path)
        self.assertEqual([at], [entry["at"] for entry in self.matched()])

    def config_store(self) -> str:
        with open(copies.store_path(self.config), encoding="utf-8") as handle:
            return handle.read()

    def write_store(self, payload: Any) -> None:
        with open(copies.store_path(self.config), "w", encoding="utf-8") as handle:
            json.dump(payload, handle)


class WhatThePageIsShownIsTheCorrectionNotTheWrapperTest(_App):
    def test_the_direction_text_the_page_opens_has_no_wrapper(self) -> None:
        self.register(now=START.timestamp() + self.session.seconds + 1)
        at = _paste(self.session, wrapped(OWN, before="Also:"))
        self.session.save(self.path)
        fact_row = next(f for f in self.user_facts() if float(f["at"]) == at)
        opened = transcript_words.direction_text(
            self.config, self.state, "claude", SHORT, str(fact_row["fact_id"])
        )
        self.assertIn(OWN, opened.text)
        self.assertNotIn("pasted_content", opened.text)
        self.assertNotIn("pasted_content", json.dumps(fact_row))

    def test_a_recognised_paste_is_not_a_later_direction_and_the_row_names_it(self) -> None:
        self.register(now=START.timestamp() + self.session.seconds + 1)
        at = _paste(self.session, wrapped(STORED))
        self.session.save(self.path)
        row = self.app().collect(show_all=True)["sessions"][0]
        self.assertEqual([at], [entry["at"] for entry in row["copied_prompts"]])
        self.assertEqual(
            "derived",
            reading_records.author_of(
                {**next(f for f in self.user_facts() if float(f["at"]) == at), "copied": True}
            ),
        )


# A paste whose tag shares its line with the reader's typed words: the one shape whose published title
# the wrapper strip changes, because the title is the first line outside any tag-only line.
INLINE = f"Also, {TAG_OPEN}Back to my goal: ship it.\nMore of the paste.\n{TAG_CLOSE}"


class AWrappedPastesFactIdIsTheOneItAlreadyHadTest(_App):
    """A reading stored before the strip cites the id the build before it gave the message (DRC-4935).

    The id hashes the title, and the strip changes the title of a paste whose tag sits on a line of
    typed words. The id is held where it was, so the citation a stored reading carries still finds
    its message, while the title the page quotes is the stripped one.
    """

    def stored_id(self) -> str:
        """What the build before the strip published for the newest message, read off the record.

        Not through `collect`: its history store keeps every id it ever published, so asking for
        the old one there would leave both standing and hide the move this guards.
        """
        with mock.patch.object(
            harness_prompts, "strip_paste_wrapper", side_effect=lambda text: text
        ):
            event = message_events._instruction_event(
                self.config, self.session.rows[-1], "claude", SHORT
            )
        assert event is not None
        return str(
            semantic_facts._semantic_fact_from_event(event, "steer", "user_message", "")["fact_id"]
        )

    def paste(self, text: str) -> float:
        self.register(now=START.timestamp() + self.session.seconds + 1)
        at = _paste(self.session, text)
        self.session.save(self.path)
        return at

    def test_the_title_loses_the_wrapper_and_the_id_does_not_change(self) -> None:
        at = self.paste(INLINE)
        before = self.stored_id()
        now = next(f for f in self.user_facts() if float(f["at"]) == at)
        self.assertNotIn("pasted_content", json.dumps(now))
        self.assertEqual(before, now["fact_id"])

    def test_a_list_content_message_keeps_its_id_with_or_without_an_image_block(self) -> None:
        blocks: dict[str, list[dict[str, Any]]] = {
            "text alone": [{"type": "text", "text": INLINE}],
            "text and image": [
                {"type": "text", "text": INLINE},
                {"type": "image", "source": {"type": "base64", "media_type": "image/png"}},
            ],
        }
        for label, content in blocks.items():
            with self.subTest(content=label):
                self.register(now=START.timestamp() + self.session.seconds + 1)
                at = _paste(self.session, "")
                self.session.rows[-1]["message"]["content"] = content
                self.session.save(self.path)
                before = self.stored_id()
                now = next(f for f in self.user_facts() if float(f["at"]) == at)
                self.assertNotIn("pasted_content", json.dumps(now))
                self.assertEqual(before, now["fact_id"])

    def test_a_paste_whose_title_the_strip_leaves_alone_keeps_its_id_too(self) -> None:
        at = self.paste(wrapped(OWN, before="Also:"))
        self.assertEqual(
            self.stored_id(),
            next(f for f in self.user_facts() if float(f["at"]) == at)["fact_id"],
        )

    def test_the_hashed_title_is_never_published(self) -> None:
        self.paste(INLINE)
        context = project_context.collect(
            self.config, self.state, [_row()], "billing", now=NOW, focus=("claude", SHORT)
        )
        # The tag is in the context for the server's own use, and in nothing a page route sends.
        self.assertIn("pasted_content", json.dumps(context))
        self.assertNotIn("pasted_content", json.dumps(message_events.for_page(context)))

    def test_a_stored_departure_resting_on_the_wrapped_paste_keeps_it(self) -> None:
        self.paste(INLINE)
        cited = self.stored_id()
        row = session_row(
            sid=SHORT,
            annotation_assessment=stored_reading(goal=row_of(DEPARTED, (cited,), clause=GOAL)),
            annotation_line_1="",
            annotation_line_2="",
            annotation_line_3="",
            annotation_window_start=0.0,
            annotation_settled_through=0.0,
        )
        result = correction.compose(
            row,
            self.user_facts(),
            floor=0.0,
            lines_judged=True,
            clock=lambda stamp: f"T{int(stamp)}",
        )
        self.assertTrue(result["ok"], result)
        text = "".join(
            part if isinstance(part, str) else "{" + part["entry"] + "}" for part in result["parts"]
        )
        self.assertIn("departed from my goal", text)
        self.assertIn("{" + cited + "}", text)


SETTLED = 95.0
FLOOR = 50.0


def _kept(fact_id: str, at: float, words: str) -> dict[str, Any]:
    return _person(fact_id, at, words)


class ADepartureNeverCitesTheReadersKeptDirectionOrACorrectionTest(_Producer):
    """The reading guard: the reader's words that settled nothing are no evidence of a departure."""

    REVISION: ClassVar[dict[str, Any]] = {"n": 1, "at": FLOOR, "goal": "add retry", "output": ""}

    def departure(self, cites: list[int]) -> str:
        return json.dumps(
            {"goal": {"result": "departure", "cites": cites, "detail": "it changed course"}}
        )

    def produce_cited(
        self, facts: list[dict[str, Any]], cites: list[int], *, settled: float | None = SETTLED
    ) -> dict[str, Any]:
        assessment, why, _ = self.produce(
            facts,
            revision=self.REVISION,
            answer=self.departure(cites),
            row={reading_records.COPIED_PROMPTS: [], "annotation_settled_through": settled},
        )
        self.assertEqual("", why)
        return cast("dict[str, Any]", assessment["criteria"]["goal"])

    def agent_after(self) -> dict[str, Any]:
        return _agent("a1", 120.0, "Pruned the stylesheets.")

    def test_a_kept_direction_is_not_cited_under_a_departure(self) -> None:
        facts = [_kept("k1", 90.0, "Also prune the stylesheets."), self.agent_after()]
        criterion = self.produce_cited(facts, [1])
        self.assertNotEqual(reading_wording.RESULT_DEPARTURE, criterion.get("result"))
        self.assertEqual((), tuple(criterion["cites"]))

    def test_a_copied_correction_is_not_cited_under_a_departure(self) -> None:
        # Only the copied flag differs from the control, and no Keep settled anything
        # (`settled=None`), so the kept-direction branch cannot be what drops the citation.
        words = _person("c1", 100.0, STORED)
        control = self.produce_cited([words, self.agent_after()], [1], settled=None)
        self.assertEqual(reading_wording.RESULT_DEPARTURE, control["result"])
        self.assertEqual(("c1",), tuple(control["cites"]))
        flagged = {**words, reading_records.COPIED_FLAG: True}
        criterion = self.produce_cited([flagged, self.agent_after()], [1], settled=None)
        self.assertNotEqual(reading_wording.RESULT_DEPARTURE, criterion.get("result"))
        self.assertEqual((), tuple(criterion["cites"]))

    def test_the_agents_own_work_beside_it_still_carries_the_departure(self) -> None:
        facts = [_kept("k1", 90.0, "Also prune the stylesheets."), self.agent_after()]
        criterion = self.produce_cited(facts, [1, 2])
        self.assertEqual(reading_wording.RESULT_DEPARTURE, criterion["result"])
        self.assertEqual(("a1",), tuple(criterion["cites"]))

    def test_a_direction_the_reader_has_not_settled_is_still_citable(self) -> None:
        facts = [_kept("u1", 110.0, "Also prune the stylesheets."), self.agent_after()]
        criterion = self.produce_cited(facts, [1, 2])
        self.assertEqual(reading_wording.RESULT_DEPARTURE, criterion["result"])
        self.assertEqual(("u1", "a1"), tuple(criterion["cites"]))

    def test_the_helper_names_exactly_the_kept_and_the_copied(self) -> None:
        facts = [
            _kept("first", 20.0, "Add retry."),
            _kept("kept", 90.0, "Also prune."),
            _kept("open", 110.0, "Now stop."),
            {**_person("copy", 100.0, STORED), reading_records.COPIED_FLAG: True},
            self.agent_after(),
        ]
        found = reading_rules.settled_reader_words(
            facts, SID["harness"], SID["sid"], floor=FLOOR, settled_through=SETTLED
        )
        self.assertEqual(frozenset({"kept", "copy"}), found)


class ACorrectionDoesNotDateADepartureToTheSteerTest(unittest.TestCase):
    """Steer back rebuilt after a steer starts from the agent's work, never from the pasted words."""

    FACTS = (
        fact("agent1", 130.0, "assistant_message", summary="Pruned."),
        {**fact("paste", 112.0, "user_message", summary="Back to my goal"), "copied": True},
        fact("kept", 104.0, "user_message", summary="Also prune the stylesheets"),
    )

    def composed(self, cites: tuple[str, ...], **over: Any) -> str:
        criteria = stored_reading(goal=row_of(DEPARTED, cites, clause=GOAL))
        row = session_row(
            annotation_assessment=criteria,
            annotation_line_1="",
            annotation_line_2="",
            annotation_line_3="",
            annotation_settled_through=106.0,
            **over,
        )
        result = correction.compose(
            row, self.FACTS, floor=100.0, lines_judged=True, clock=lambda at: f"T{int(at)}"
        )
        self.assertTrue(result["ok"], result)
        return "".join(
            part if isinstance(part, str) else "{" + part["entry"] + "}" for part in result["parts"]
        )

    def test_the_date_is_the_agents_work_not_the_pasted_correction(self) -> None:
        text = self.composed(("paste", "agent1"))
        self.assertIn("departed from my goal at T130{agent1}", text)
        self.assertNotIn("{paste}", text)

    def test_a_kept_direction_does_not_date_it_either(self) -> None:
        text = self.composed(("kept", "agent1"))
        self.assertIn("departed from my goal at T130{agent1}", text)

    def test_a_departure_resting_only_on_those_words_names_no_moment(self) -> None:
        # Nothing the reader did not say stands behind it, so there is no departure to date.
        criteria = stored_reading(goal=row_of(DEPARTED, ("paste", "kept"), clause=GOAL))
        row = session_row(
            annotation_assessment=criteria,
            annotation_line_1="",
            annotation_line_2="",
            annotation_line_3="",
            annotation_settled_through=106.0,
        )
        result = correction.compose(
            row, self.FACTS, floor=100.0, lines_judged=True, clock=lambda at: f"T{int(at)}"
        )
        text = "".join(
            p if isinstance(p, str) else "{" + p["entry"] + "}" for p in result.get("parts", [])
        )
        self.assertNotIn("departed from my goal", text)


if __name__ == "__main__":
    unittest.main()
