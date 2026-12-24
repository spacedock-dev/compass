"""A session another local Claude Code session started is drafted from that message, under its
sender (#1354).

A cross-session message is a `user` record marked `isMeta`, so every prompt reader passed it over
and a session opened by one showed no goal at all. The owner ruled that a verified local peer's
message may draft the goal, shown as sent by that session and never as words the reader typed.
Only the first-prompt read takes it: the latest prompt and the instruction line still read typed
prompts only.

The records are hand-written in the shape docs/captures/claude/peer-message-shapes-2.1.337-macos.jsonl
records, with placeholder prose and names only.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from compass_runtime import annotations as annotation_store
from compass_runtime import (
    harness_prompts,
    history,
    reading,
    reading_records,
    records,
    terminal_intent,
    terminal_sessions,
    transcripts,
)
from compass_runtime import sessions as runtime_sessions

from .fixtures import _iso
from .support import make_runtime

WHEN = 1780019200.0
ASKED = "Burn down issue 3 in this checkout and open a pull request"
TYPED = "Then rename the helper and rerun the tests"


def _user(when: float, content: str, **extra: Any) -> dict[str, Any]:
    return {
        "type": "user",
        "timestamp": _iso(when),
        "message": {"role": "user", "content": content},
        **extra,
    }


def _peer(when: float, body: str = ASKED, name: str = "board-47", **origin: Any) -> dict[str, Any]:
    """A cross-session message as Claude Code 2.1.337 records it in the receiving session."""
    envelope = (
        "Another Claude session sent a message:\n"
        f'<cross-session-message from="uds:/tmp/s.sock" from-name="{name}" from-mode="default">\n'
        f"{body}\n</cross-session-message>\n\nThis came from another Claude session."
    )
    return _user(
        when,
        envelope,
        isMeta=True,
        promptSource="system",
        turnOrigin="peer",
        origin={
            "kind": "peer",
            "from": "uds:/tmp/s.sock",
            "name": name,
            "body": body,
            "msg_id": "m-1",
            "fromMode": "default",
            "verifiedPeerPid": 1,
            "verifiedLocal": True,
            **origin,
        },
    )


def _first(rows: list[dict[str, Any]], harness: str = "claude") -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as home:
        config, state = make_runtime()
        path = Path(home, "session.jsonl")
        path.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
        return transcripts.first_prompt(config, state, str(path), harness)


class APeerMessageDraftsTheFirstPromptTest(unittest.TestCase):
    def test_a_session_a_peer_started_drafts_from_the_message_under_its_sender(self) -> None:
        self.assertEqual(
            {
                "first_prompt": ASKED,
                "first_prompt_at": WHEN,
                "first_prompt_control": False,
                "first_prompt_sender": "board-47",
                "first_prompt_cut": False,
            },
            _first([_peer(WHEN), _user(WHEN + 10, TYPED)]),
        )

    def test_a_typed_first_prompt_has_no_sender(self) -> None:
        result = _first([_user(WHEN, TYPED), _peer(WHEN + 10)])
        self.assertEqual((TYPED, None), (result["first_prompt"], result["first_prompt_sender"]))

    def test_the_draft_is_the_peer_s_words_not_the_envelope(self) -> None:
        # The content string wraps the body in harness lines on both sides; only `origin.body`
        # is what the sending session wrote.
        result = _first([_peer(WHEN)])
        self.assertNotIn("cross-session", result["first_prompt"])
        self.assertNotIn("Another Claude session", result["first_prompt"])

    def test_the_sender_name_is_bounded_and_on_one_line(self) -> None:
        result = _first([_peer(WHEN, name="board\n" + "x" * 300)])
        sender = result["first_prompt_sender"]
        self.assertNotIn("\n", sender)
        self.assertLessEqual(len(sender), harness_prompts.PROMPT_TITLE_CAP_CHARS + 1)


class OnlyAVerifiedLocalPeerCountsTest(unittest.TestCase):
    def test_an_unverified_peer_is_passed_over(self) -> None:
        for origin in ({"verifiedLocal": False}, {"verifiedLocal": "true"}, {"kind": "remote"}):
            with self.subTest(origin=origin):
                result = _first([_peer(WHEN, **origin), _user(WHEN + 10, TYPED)])
                self.assertEqual(
                    (TYPED, None), (result["first_prompt"], result["first_prompt_sender"])
                )

    def test_a_peer_record_without_its_body_or_name_is_passed_over(self) -> None:
        # A name of only format or control characters would publish as a blank sender.
        for origin in (
            {"body": None},
            {"body": "  "},
            {"name": ""},
            {"name": 7},
            {"name": "\u202e"},
            {"name": "\u200b\u200b"},
            {"name": "\x00"},
            {"name": "\ufeff \u2060"},
        ):
            with self.subTest(origin=origin):
                result = _first([_peer(WHEN, **origin), _user(WHEN + 10, TYPED)])
                self.assertEqual(TYPED, result["first_prompt"])

    def test_a_peer_shape_that_is_not_meta_or_is_a_sidechain_is_not_a_peer(self) -> None:
        not_meta = _peer(WHEN)
        not_meta["isMeta"] = False
        sidechain = _peer(WHEN)
        sidechain["isSidechain"] = True
        self.assertIsNone(harness_prompts.peer_prompt(not_meta))
        self.assertIsNone(harness_prompts.peer_prompt(sidechain))
        self.assertEqual(TYPED, _first([sidechain, _user(WHEN + 10, TYPED)])["first_prompt"])

    def test_other_meta_records_are_still_passed_over(self) -> None:
        caveat = _user(WHEN, "Caveat: the messages below were generated by the user", isMeta=True)
        self.assertEqual(TYPED, _first([caveat, _user(WHEN + 10, TYPED)])["first_prompt"])

    def test_a_peer_s_control_text_is_passed_over_rather_than_ending_the_read(self) -> None:
        # Typed, `/clear` stops the read and drafts nothing (DRC-4766). Sent by a peer, the
        # harness does not run it, so it is neither a control nor a goal.
        result = _first([_peer(WHEN, body="/clear"), _user(WHEN + 10, TYPED)])
        self.assertEqual(
            (TYPED, False, None),
            (
                result["first_prompt"],
                result["first_prompt_control"],
                result["first_prompt_sender"],
            ),
        )

    def test_a_codex_transcript_never_has_a_sender(self) -> None:
        self.assertIsNone(_first([_peer(WHEN)], harness="codex")["first_prompt_sender"])


class APeerMessageIsStillNotATypedPromptTest(unittest.TestCase):
    """The latest prompt, the instruction and typed consent read typed prompts only."""

    def test_no_turn_reader_takes_a_peer_message_as_a_prompt(self) -> None:
        peer = _peer(WHEN)
        self.assertIsNone(records._turn_signal(peer, "claude"))
        self.assertFalse(records.person_prompt_record(peer))
        self.assertFalse(records.claude_prompt_record(peer))

    def test_history_keeps_the_reader_s_first_prompt_but_not_a_peer_s(self) -> None:
        # The history allowlist admits the reader's own first prompt. A peer's, kept without
        # its sender, would draft an ended session's goal as the reader's words.
        row = {"harness": "claude", "sid": "s", "state": "idle", "last_activity": WHEN}
        typed = history.observation({**row, "first_prompt": TYPED, "first_prompt_at": WHEN})
        sent = history.observation(
            {**row, "first_prompt": ASKED, "first_prompt_at": WHEN, "first_prompt_sender": "b"}
        )
        assert typed is not None and sent is not None
        self.assertEqual((TYPED, WHEN), (typed["first_prompt"], typed["first_prompt_at"]))
        self.assertEqual(("", None), (sent["first_prompt"], sent["first_prompt_at"]))
        self.assertNotIn("first_prompt_sender", history.OBSERVATION_FIELDS)

    def test_the_absent_value_is_no_sender(self) -> None:
        self.assertIsNone(runtime_sessions.base_session("claude", "s", "p")["first_prompt_sender"])


if __name__ == "__main__":
    unittest.main()


SENT_ROW: dict[str, Any] = {
    "harness": "claude",
    "sid": "s",
    "first_prompt": ASKED,
    "first_prompt_at": WHEN,
    "first_prompt_control": False,
    "first_prompt_sender": "board-47",
}
TYPED_ROW: dict[str, Any] = {**SENT_ROW, "first_prompt": TYPED, "first_prompt_sender": None}


class ASentGoalKeepsItsOwnSourceTest(unittest.TestCase):
    """Drafted or saved, a peer's message is `sent-prompt` and named for its sender (#1354)."""

    def test_the_first_prompt_drafts_under_one_source_or_the_other(self) -> None:
        self.assertEqual(records.PROMPT_SENT, records.first_prompt_source(SENT_ROW))
        self.assertEqual("first-prompt", records.first_prompt_source(TYPED_ROW))
        self.assertIn(records.PROMPT_SENT, records.PROMPT_SOURCES)

    def test_the_server_adopts_a_peer_s_message_only_as_sent(self) -> None:
        self.assertEqual(
            (ASKED, WHEN), annotation_store.prompt_candidate(dict(SENT_ROW), records.PROMPT_SENT)
        )
        self.assertEqual(
            ("", None), annotation_store.prompt_candidate(dict(SENT_ROW), "first-prompt")
        )
        self.assertEqual(
            ("", None), annotation_store.prompt_candidate(dict(TYPED_ROW), records.PROMPT_SENT)
        )
        self.assertEqual(
            (TYPED, WHEN), annotation_store.prompt_candidate(dict(TYPED_ROW), "first-prompt")
        )

    def test_the_terminal_names_the_sender_drafted_and_saved(self) -> None:
        drafted = terminal_sessions._goal(dict(SENT_ROW), annotate=True, unreadable=False)
        self.assertEqual(("Goal · sent by session board-47", ASKED), drafted)
        saved = {**SENT_ROW, "annotation_goal": ASKED, "annotation_goal_source": "sent-prompt"}
        self.assertEqual(
            "Goal · sent by session board-47",
            terminal_sessions._goal(saved, annotate=True, unreadable=False)[0],
        )
        gone = {**saved, "first_prompt_sender": None}
        self.assertEqual(
            "Goal · sent by another session",
            terminal_sessions._goal(gone, annotate=True, unreadable=False)[0],
        )

    def test_the_source_line_never_calls_it_the_reader_s_prompt(self) -> None:
        payload = {"annotate": True}
        self.assertEqual(
            "Drafted from the message session board-47 sent · not saved",
            terminal_intent.goal_source_line(SENT_ROW, payload),
        )
        saved = {**SENT_ROW, "annotation_goal": ASKED, "annotation_goal_source": "sent-prompt"}
        line = terminal_intent.goal_source_line(saved, payload)
        self.assertEqual("From the message session board-47 sent · saved", line)
        self.assertNotIn("your", line)

    def test_a_reading_never_looks_for_the_reader_s_message_behind_a_sent_goal(self) -> None:
        fact = {
            "type": "user_message",
            "fact_id": "f1",
            "at": WHEN,
            "source_session": {"harness": "claude", "sid": "s"},
            reading_records.WORDS_FIELD: ASKED,
        }
        revision = {"goal": ASKED, "goal_source": "first-prompt", "goal_source_at": WHEN}
        self.assertEqual(("f1", ASKED), reading.adopted_prompt(revision, [fact], "claude", "s"))
        sent = {**revision, "goal_source": records.PROMPT_SENT}
        self.assertIsNone(reading.adopted_prompt(sent, [fact], "claude", "s"))

    def test_history_keeps_the_saved_source(self) -> None:
        self.assertEqual(records.PROMPT_SENT, history._goal_source(records.PROMPT_SENT))
