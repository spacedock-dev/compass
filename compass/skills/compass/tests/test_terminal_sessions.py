"""`--sessions`: the terminal listing against the board's Sessions screen and Attention queue.

The recorded payload and the expected file are the ones `frontend/src/sessions/terminalParity.test.ts`
checks the board against, so a pass here and a pass there mean the terminal and the board give one
answer for the same payload.

`session-groups.json` comes from the board. The frontend parity test documents how to generate a
candidate from the mounted board.
"""

from __future__ import annotations

import copy
import json
import re
import unittest
from typing import Any

from compass_runtime import events, terminal_sessions
from compass_runtime.board_explanations import expand

from .support import SERVER_PATH

ROOT = SERVER_PATH.parents[3]
FIXTURES = ROOT / "frontend" / "test" / "fixtures"
PAYLOAD: dict[str, Any] = expand(
    json.loads(
        (FIXTURES / "client-contract" / "data-session-states.json").read_text(encoding="utf-8")
    )["response"]["body"]
)
GROUPS: dict[str, Any] = json.loads((FIXTURES / "session-groups.json").read_text(encoding="utf-8"))
EXPECTED: dict[str, Any] = GROUPS["board"]
VOCABULARY: dict[str, Any] = json.loads((FIXTURES / "vocabulary.json").read_text(encoding="utf-8"))
NOTHING = "Nothing is reported as waiting on you."
WORDING = json.loads((FIXTURES / "terminal-wording.json").read_text(encoding="utf-8"))
PROGRESS = WORDING["drift"]
DEPARTURES = {token: PROGRESS["levels"][token] for token in ("medium", "high", "extreme")}
ESC = "\x1b"
NASTY = f"plain {ESC}]52;c;QUJD\x07{ESC}[31mred{ESC}[0m \u202eevil\u2066 tail\x00\x08\x9b\n\tsecond line"


def board() -> terminal_sessions.Board:
    return terminal_sessions.board(PAYLOAD)


def keys(entries: list[Any]) -> list[list[str]]:
    return [[entry.harness, entry.sid] for entry in entries]


def with_rows(**changes: Any) -> dict[str, Any]:
    """The recorded payload with fields changed on the row named by `sid` in each change."""
    payload = copy.deepcopy(PAYLOAD)
    for sid, fields in changes.items():
        for row in payload["sessions"]:
            if row["sid"] == sid:
                row.update(fields)
    return payload


class ListProjectionTest(unittest.TestCase):
    def test_finished_run_origin_survives_the_list_projection(self) -> None:
        for headless in (True, False, None):
            with self.subTest(headless=headless):
                payload = {"sessions": [{"headless": headless}]}
                self.assertIs(
                    terminal_sessions.list_payload(payload)["sessions"][0].get("headless"),
                    headless,
                )

    def test_project_location_provenance_survives_the_terminal_projection(self) -> None:
        for source in (
            "git common directory",
            "working directory path",
            "inferred Claude worktree layout",
            "collector project label",
        ):
            with self.subTest(source=source):
                payload = {"sessions": [{"sid": "s", "project_identity_source": source}]}
                self.assertEqual(payload, terminal_sessions.list_payload(payload))

    def assert_same_lists(self, payload: dict[str, Any]) -> None:
        projected = terminal_sessions.list_payload(payload)
        self.assertEqual(
            terminal_sessions.render_sessions(payload), terminal_sessions.render_sessions(projected)
        )
        for exclude in (None, WaitingCallerTest.CALLER):
            options: dict[str, Any] = {
                "port": 4553,
                "exclude": exclude,
                "nothing": NOTHING,
                "caveat": "Caller unknown",
            }
            self.assertEqual(
                terminal_sessions.render_waiting(payload, **options),
                terminal_sessions.render_waiting(projected, **options),
            )

    def test_a_person_reads_the_same_two_lists_from_the_recorded_board(self) -> None:
        self.assert_same_lists(PAYLOAD)

    def test_a_person_keeps_ambiguous_asks_risks_and_unknown_ends_in_their_places(self) -> None:
        payload = copy.deepcopy(PAYLOAD)
        payload["sessions"].append({**payload["sessions"][1], "project": "elsewhere"})
        for fields in (
            {"loop": {"errors": 3, "failures": 5}},
            {"loop": {"errors": 4, "recovered": True}},
            {
                "delegated_launches": 2,
                "delegated_unpaired": 1,
                "delegated_quiet_since": 1_899_995_000.0,
            },
        ):
            self.assert_same_lists(with_rows(a7b8c9d0=fields))
        payload["asks"][1]["age_sec"] = 900
        for annotate in (False, True):
            payload["annotate"] = annotate
            payload["ends_observable"] = False
            payload["annotate_unreadable"] = True
            self.assert_same_lists(payload)

    def test_a_person_is_not_told_an_invalid_assessment_is_a_departure(self) -> None:
        payload = with_rows(
            f6a7b8c9={
                "departures": [],
                "annotation_assessment": {
                    "read_at": 1_899_999_000.0,
                    "criteria": {"goal": {"result": "departure", "cites": ["step three"]}},
                    "unknown": "invalidates this assessment",
                },
            }
        )
        projected = terminal_sessions.list_payload(payload)
        row = next(r for r in projected["sessions"] if r["sid"] == "f6a7b8c9")
        self.assertIn("unknown", row["annotation_assessment"])
        self.assertNotIn(["claude", "f6a7b8c9"], keys(terminal_sessions.board(projected).active))
        self.assert_same_lists(payload)

    def test_a_held_codex_title_is_reader_text_and_cannot_draft_the_row_goal(self) -> None:
        source = {
            "harness": "codex",
            "title": "Rename the queue workers.",
            "prompt_states_work": True,
            "prompt_at": 100,
            "codex_held_prompt_fields": ["title"],
        }
        self.assertEqual(
            ("Goal", ""), terminal_sessions._goal(source, annotate=True, unreadable=False)
        )
        self.assertEqual(
            ("Goal · your latest prompt", source["title"]),
            terminal_sessions._goal(
                {**source, "codex_held_prompt_fields": []}, annotate=True, unreadable=False
            ),
        )

    def test_a_person_downloads_only_list_fields_without_changing_the_page_payload(self) -> None:
        payload = copy.deepcopy(PAYLOAD)
        row = payload["sessions"][0]
        row.update(
            {
                "future_field": "not a terminal field",
                "tasks": [{"status": "pending", "subject": "Ship it", "details": "large"}],
                "turn": {"long": True, "details": "large"},
                "instruction": {"label": "Goal", "text": "Ship it", "at": 10, "details": "large"},
                "session_goal": {
                    "text": "Ship it",
                    "offered": True,
                    "cut": False,
                    "at": 10,
                    "details": "large",
                },
                "copied_prompts": [{"quoted_as": "goal", "text": "large"}],
                "departures": [{"at": 10, "details": "large"}],
                "loop": {"errors": 2, "details": "large"},
            }
        )
        for harness in payload["harnesses"]:
            harness["future_field"] = "unused"
        for ask in payload["asks"]:
            ask["future_field"] = "unused"
        payload["history"] = {"large": "x" * 100_000}
        payload["tripwires"] = {"enabled": True, "sources": [{"large": "x" * 100_000}]}
        before = copy.deepcopy(payload)
        projected = terminal_sessions.list_payload(payload)
        self.assertEqual(before, payload)
        self.assertEqual({"enabled": True}, projected["tripwires"])
        self.assertEqual(
            {
                "sessions",
                "harnesses",
                "generated",
                "window_hours",
                "show_all",
                "tripwires",
                "ends_observable",
                "ask",
                "asks",
                "annotate",
                "annotate_unreadable",
                "reading_routes",
                "checkout_files",
            }
            & payload.keys(),
            projected.keys(),
        )
        allowed = {
            "declared_parent",
            "declared_parent_state",
            "waiting_on_child",
            "group",
            "group_source",
            "harness",
            "sid",
            "project",
            "project_key",
            "project_identity_source",
            "project_name",
            "spacedock",
            "subagents",
            "subagent_hierarchy",
            "subagent_events",
            "resume_id",
            "state",
            "state_detail",
            "acquisition",
            "stored_progress",
            "wait_unconfirmed",
            "blocked_since",
            "title",
            "title_prompt",
            "first_prompt_control",
            "last_activity",
            "tasks",
            "turn",
            "ended_at",
            "finished_at",
            "turn_end_at",
            "headless",
            "dirty",
            "git_reading",
            "changed",
            "source_gaps",
            "instruction",
            "first_prompt",
            "first_prompt_at",
            "first_prompt_sender",
            "prompt_states_work",
            "prompt_at",
            "session_goal",
            "copied_prompts",
            "codex_held_prompt_fields",
            "codex_prompt_sources",
            "annotation_goal",
            "annotation_goal_unreadable",
            "annotation_line_1",
            "annotation_line_2",
            "annotation_line_3",
            "annotation_line_4",
            "annotation_line_5",
            "annotation_line_6",
            "annotation_reading_count",
            "annotation_reading_withheld",
            "annotation_reading_refused",
            "departure_checked",
            "annotation_goal_source",
            "annotation_assessment",
            "departures",
            "loop",
            "delegated_launches",
            "delegated_unpaired",
            "delegated_quiet_since",
        }
        self.assertEqual(allowed & row.keys(), projected["sessions"][0].keys())
        for harness in projected["harnesses"]:
            self.assertEqual(
                {"key", "label", "error", "reports_needs_input"} & payload["harnesses"][0].keys(),
                harness.keys(),
            )
        for original, ask in zip(payload["asks"], projected["asks"], strict=True):
            self.assertEqual(
                {"id", "harness", "session_id", "project", "question", "options", "age_sec"}
                & original.keys(),
                ask.keys(),
            )
        for field, expected in (
            ("tasks", [{"status": "pending", "subject": "Ship it"}]),
            ("turn", {"long": True}),
            ("instruction", {"label": "Goal", "text": "Ship it", "at": 10}),
            ("session_goal", {"text": "Ship it", "offered": True, "cut": False, "at": 10}),
            ("copied_prompts", [{"quoted_as": "goal"}]),
            ("departures", [{"at": 10}]),
            ("loop", {"errors": 2}),
        ):
            self.assertEqual(expected, projected["sessions"][0][field])
        self.assertLess(len(json.dumps(projected)), len(json.dumps(PAYLOAD)) // 3)


class AbsenceWordTest(unittest.TestCase):
    """The grey line under a row's goal, and the Goal cell when the saved goal cannot be read.

    The same cases `frontend/src/sessions/rowAbsence.test.ts` holds the board to, with invented rows.
    """

    ABSENT: dict[str, Any] = {  # noqa: RUF012
        "annotation_goal": "",
        "annotation_goal_why": "No goal typed for this session.",
    }
    DRAFT: dict[str, Any] = {  # noqa: RUF012
        "first_prompt": "Write the acme summary",
        "first_prompt_at": 4_940,
    }
    SAVED: dict[str, Any] = {"annotation_goal": "Ship the acme release"}  # noqa: RUF012
    READING: dict[str, Any] = {  # noqa: RUF012
        "revision_read": 1,
        "read_at": 4_900,
        "scope": "last-turn",
        "criteria": {"goal": {"result": "consistent with the evidence read", "cites": []}},
    }

    def entry(self, fields: dict[str, Any], **top: Any) -> terminal_sessions.Entry:
        payload = {
            "generated": 5_000,
            "annotate": True,
            "reading_routes": {"claude": {}, "codex": {}, "pi": {}},
            "sessions": [
                {"harness": "claude", "sid": "acme", "project": "acme", "state": "idle", **fields}
            ],
            **top,
        }
        (one,) = [
            *terminal_sessions.board(payload).active,
            *terminal_sessions.board(payload).history,
        ]
        return one

    def test_the_words_the_board_proves(self) -> None:
        for name, fields, word in (
            ("saved goal never checked", self.SAVED, "Not checked yet"),
            (
                "saved lines only",
                {**self.ABSENT, "annotation_line_1": "A summary exists"},
                "Not checked yet",
            ),
            ("pi row", {"harness": "pi", **self.SAVED}, "Not checked yet"),
            # A check adopts the draft first, so a draft is a goal that has yet to be checked.
            ("draft only", {**self.ABSENT, **self.DRAFT}, "Not checked yet"),
            (
                "discarded draft",
                {"annotation_goal": "", "annotation_discarded_at": 4_995, **self.DRAFT},
                "Not checked yet",
            ),
        ):
            with self.subTest(name):
                self.assertEqual(word, self.entry(fields).absence)

    def test_the_rows_that_say_nothing(self) -> None:
        departing = {
            "result": "departure",
            "cites": ["f1"],
        }
        for name, fields in (
            ("no goal, no draft", self.ABSENT),
            ("a prompt with no time", {**self.ABSENT, "first_prompt": "Write the summary"}),
            ("opened with a control", {**self.ABSENT, **self.DRAFT, "first_prompt_control": True}),
            ("codex with a goal", {"harness": "codex", **self.SAVED}),
            ("codex draft", {"harness": "codex", **self.ABSENT, **self.DRAFT}),
            (
                "stored departure",
                {
                    **self.SAVED,
                    "annotation_assessment": {**self.READING, "criteria": {"goal": departing}},
                },
            ),
            ("stored reading", {**self.SAVED, "annotation_assessment": self.READING}),
            ("refused", {**self.SAVED, "annotation_reading_refused": True}),
            ("withheld", {**self.SAVED, "annotation_reading_withheld": "idle-unknown"}),
            ("pressed", {**self.SAVED, "annotation_reading_count": 1}),
            ("checked, nothing found", {**self.SAVED, "departure_checked": True}),
            ("raised", {**self.SAVED, "departures": [{"at": 4_999}]}),
            (
                "entry unreadable",
                {
                    **self.ABSENT,
                    **self.DRAFT,
                    "annotation_goal_why": "",
                    "annotation_goal_unreadable": True,
                },
            ),
        ):
            with self.subTest(name):
                self.assertIsNone(self.entry(fields).absence)

    def test_no_route_annotations_off_or_an_unreadable_store_say_nothing(self) -> None:
        self.assertIsNone(self.entry(self.SAVED, reading_routes={"codex": {}}).absence)
        self.assertIsNone(self.entry(self.SAVED, annotate=False).absence)
        for fields in (self.SAVED, {**self.ABSENT, **self.DRAFT}):
            self.assertIsNone(self.entry(fields, annotate_unreadable="cannot read").absence)
            self.assertIsNone(self.entry(fields, reading_routes={"codex": {}}).absence)

    def test_an_unreadable_goal_is_unavailable_and_never_no_goal_or_a_prompt(self) -> None:
        for fields, top in (
            ({**self.ABSENT, **self.DRAFT}, {"annotate_unreadable": "cannot read"}),
            ({**self.ABSENT, **self.DRAFT, "annotation_goal_unreadable": True}, {}),
            (self.SAVED, {"annotate_unreadable": "cannot read"}),
        ):
            with self.subTest(fields=fields, top=top):
                one = self.entry(fields, **top)
                self.assertEqual(("Goal", "Saved goal unavailable"), (one.goal_label, one.goal))

    def test_saved_lines_without_a_goal_name_the_expected_outcome_not_no_goal(self) -> None:
        one = self.entry({**self.ABSENT, "annotation_line_2": "Done when it ships"})
        self.assertEqual(
            (WORDING["goalCell"]["doneLooksLike"], "Done when it ships"), (one.goal_label, one.goal)
        )
        self.assertEqual(WORDING["goalCell"]["doneLooksLike"], terminal_sessions.DONE_LOOKS_LIKE)
        self.assertEqual("Not checked yet", one.absence)
        drafted = self.entry({**self.ABSENT, **self.DRAFT, "annotation_line_2": "Done"})
        self.assertEqual("Goal · your first prompt", drafted.goal_label)

    def test_the_listing_prints_the_word_under_the_goal(self) -> None:
        payload = {
            "generated": 5_000,
            "annotate": True,
            "reading_routes": {"claude": {}},
            "sessions": [{"harness": "claude", "sid": "acme", "state": "idle", **self.SAVED}],
        }
        lines = terminal_sessions.render_sessions(payload)
        at = lines.index("  Goal · your words: Ship the acme release")
        self.assertEqual("  Not checked yet", lines[at + 1])

    def test_the_list_keeps_what_the_word_reads_and_only_the_route_names(self) -> None:
        payload = {
            "annotate": True,
            "reading_routes": {"claude": {"capacity": "x" * 1000}, "bad": "no"},
            "sessions": [
                {
                    "harness": "claude",
                    "sid": "a",
                    "annotation_line_3": "x",
                    "departure_checked": True,
                }
            ],
        }
        projected = terminal_sessions.list_payload(payload)
        self.assertEqual({"claude": {}}, projected["reading_routes"])
        for key in ("annotation_line_3", "departure_checked"):
            self.assertIn(key, projected["sessions"][0])


class BoardParityTest(unittest.TestCase):
    def test_now_matches_the_page_for_finished_runs_and_precedence_through_projection(self) -> None:
        cases = json.loads((FIXTURES / "finished-run-terminal.json").read_text(encoding="utf-8"))
        for case in cases:
            for projected in (False, True):
                with self.subTest(case=case["name"], projected=projected):
                    payload = case["payload"]
                    if projected:
                        payload = terminal_sessions.list_payload(payload)
                    got = terminal_sessions.board(payload)
                    (entry,) = [*got.active, *got.history]
                    self.assertEqual(case["now"], entry.now)
                    self.assertIn(
                        f"  Now: {case['now']}",
                        "\n".join(terminal_sessions.render_sessions(payload)),
                    )

    def test_the_groups_hold_the_sessions_the_board_holds_in_the_board_order(self) -> None:
        got = board()

        self.assertEqual([row["key"] for row in EXPECTED["active"]], keys(got.active))
        self.assertEqual([row["key"] for row in EXPECTED["history"]], keys(got.history))

    def test_every_row_says_what_the_board_says_about_state_outcome_git_and_the_command(
        self,
    ) -> None:
        got = board()

        for group in ("active", "history"):
            for expected, entry in zip(EXPECTED[group], getattr(got, group), strict=True):
                with self.subTest(group=group, key=expected["key"]):
                    self.assertEqual(
                        {
                            "state": expected["state"],
                            "outcome": expected["outcome"],
                            "git": expected["git"],
                            "command": expected["command"],
                            "ended": expected["ended"],
                            "drift": expected["drift"],
                            "absence": expected["absence"],
                        },
                        {
                            "state": entry.state,
                            "outcome": entry.outcome,
                            "git": entry.git,
                            "command": entry.command,
                            "ended": entry.ended,
                            "drift": entry.drift,
                            "absence": entry.absence,
                        },
                    )

    def test_the_waiting_list_holds_the_sessions_the_attention_queue_holds_in_its_order(
        self,
    ) -> None:
        got = [
            [waiter.entry.harness, waiter.entry.sid]
            if waiter.entry
            else ["ask", waiter.asks[0]["id"]]
            for waiter in board().waiting
        ]

        self.assertEqual(EXPECTED["waiting"], got)

    def test_an_unowned_request_keeps_the_age_the_board_shows(self) -> None:
        self.assertEqual(
            GROUPS["unownedWaits"],
            [
                [waiter.asks[0]["id"], waiter.age]
                for waiter in board().waiting
                if waiter.entry is None
            ],
        )

    def test_unusable_timestamps_keep_the_end_and_wait_without_an_age(self) -> None:
        for case in GROUPS["unusableAges"]:
            generated, stamp = case["generated"], case["stamp"]
            payload = {
                "generated": generated,
                "sessions": [
                    {"harness": "claude", "sid": "end", "project": "p", "ended_at": stamp},
                    {
                        "harness": "claude",
                        "sid": "wait",
                        "project": "p",
                        "state": "needs_input",
                        "blocked_since": stamp,
                    },
                ],
            }
            for projected in (False, True):
                with self.subTest(generated=generated, stamp=stamp, projected=projected):
                    data = terminal_sessions.list_payload(payload) if projected else payload
                    shown = terminal_sessions.board(data)
                    self.assertEqual(case["ended"], [[row.now, row.ended] for row in shown.history])
                    self.assertEqual(case["waiting"], [waiter.age for waiter in shown.waiting])

    def test_an_idle_row_with_a_recorded_departure_is_promoted_into_the_active_group(self) -> None:
        self.assertIn(["claude", "f6a7b8c9"], keys(board().active))

    def test_a_departure_promotes_nothing_while_annotations_are_off(self) -> None:
        payload = {**PAYLOAD, "annotate": False}

        got = terminal_sessions.board(payload)

        self.assertNotIn(["claude", "f6a7b8c9"], keys(got.active))
        self.assertIn(["claude", "f6a7b8c9"], keys(got.history))
        self.assertTrue(all(entry.drift is None for entry in got.history))

    def test_an_ask_names_its_owner_only_where_exactly_one_row_matches(self) -> None:
        payload = copy.deepcopy(PAYLOAD)
        twin = copy.deepcopy(next(r for r in payload["sessions"] if r["sid"] == "b2c3d4e5"))
        twin["project"] = "elsewhere"
        payload["sessions"].append(twin)

        waiting = terminal_sessions.board(payload).waiting

        self.assertTrue(all(waiter.entry is None for waiter in waiting if waiter.asks))

    def test_the_two_vocabularies_ported_from_the_page_equal_the_recorded_ones(self) -> None:
        self.assertEqual(
            VOCABULARY["assessmentKeys"], list(terminal_sessions.READING_ASSESSMENT_KEYS)
        )
        self.assertEqual("claims", terminal_sessions.READING_CLAIMS)


class WaitingCallerTest(unittest.TestCase):
    CALLER = "b2c3d4e5-11111111-2222-4333-8444-555500000002"

    def sids(self, exclude: str | None) -> list[str]:
        return [
            waiter.entry.sid
            for waiter in terminal_sessions.board(PAYLOAD, exclude=exclude).waiting
            if waiter.entry
        ]

    def test_the_caller_is_left_out_by_the_resume_id_of_its_row(self) -> None:
        self.assertNotIn("b2c3d4e5", self.sids(self.CALLER))
        self.assertIn("b2c3d4e5", self.sids(None))

    def test_the_caller_is_left_out_by_the_eight_character_prefix_when_a_row_has_no_resume_id(
        self,
    ) -> None:
        payload = with_rows(b2c3d4e5={"resume_id": None})

        got = terminal_sessions.board(payload, exclude=self.CALLER).waiting

        self.assertNotIn("b2c3d4e5", [w.entry.sid for w in got if w.entry])

    def test_only_a_claude_row_can_be_the_caller(self) -> None:
        payload = with_rows(**{"019c0000-1111-7222-8333-444455556666": {"harness": "gemini"}})

        got = terminal_sessions.board(payload, exclude="019c0000-1111-7222-8333-444455556666")

        self.assertIn(
            "019c0000-1111-7222-8333-444455556666",
            [w.entry.sid for w in got.waiting if w.entry],
        )

    def test_a_caller_id_that_is_not_uuid_shaped_leaves_nobody_out(self) -> None:
        for bad in ("not a uuid at all", "zzzzzzzz-zzzz", "b2c3"):
            with self.subTest(bad=bad):
                self.assertEqual(self.sids(None), self.sids(bad))

    def test_the_prefix_rule_is_the_one_the_event_ingress_keys_claude_rows_by(self) -> None:
        for raw in (self.CALLER, "ABCDEF12-0000", "short", "ghijklmn-xx"):
            with self.subTest(raw=raw):
                self.assertEqual(
                    events.normalize_session_id("claude", raw),
                    terminal_sessions.claude_sid(raw),
                )


class SessionsRenderTest(unittest.TestCase):
    def render(self, payload: dict[str, Any] | None = None) -> list[str]:
        return terminal_sessions.render_sessions(payload or PAYLOAD)

    def test_active_sessions_come_first_and_recent_ones_follow_under_their_own_heading(
        self,
    ) -> None:
        lines = self.render()

        active, history = (lines.index(label) for label in GROUPS["headings"][0]["labels"])
        self.assertLess(active, history)
        self.assertLess(lines.index(next(x for x in lines if "Wire the parser" in x)), history)
        self.assertGreater(lines.index(next(x for x in lines if "Idle and recent" in x)), history)

    def test_a_row_names_its_harness_project_state_and_the_first_line_of_its_goal(self) -> None:
        payload = with_rows(
            a1b2c3d4={
                "annotation_goal": "Ship the parser\nsecond line is not shown",
                "annotation_goal_source": "typed",
            }
        )

        text = "\n".join(self.render(payload))

        self.assertRegex(text, r"Working +Claude Code +alpha-app")
        self.assertIn("Ship the parser", text)
        self.assertNotIn("second line is not shown", text)

    def test_a_long_goal_is_cut_at_one_hundred_and_twenty_characters(self) -> None:
        payload = with_rows(a1b2c3d4={"annotation_goal": "g" * 400})

        line = next(x for x in self.render(payload) if "ggg" in x)

        self.assertIn("g" * 119 + "…", line)
        self.assertNotIn("g" * 121, line)

    def test_the_stop_and_end_sentences_print_on_exactly_the_rows_the_board_draws_them_on(
        self,
    ) -> None:
        text = "\n".join(self.render())
        expected = [
            row["outcome"]
            for group in ("active", "history")
            for row in EXPECTED[group]
            if row["outcome"]
        ]

        found = re.findall(r"(Session ended[^\n]*|Stop observed[^\n]*|Turn stop in [^\n]*)", text)

        self.assertEqual(len(expected), len(found))
        for sentence in expected:
            self.assertIn(sentence, text)

    def test_the_changed_entry_count_prints_where_the_probe_published_one(self) -> None:
        text = "\n".join(self.render())

        self.assertIn("3 changed entries", text)
        self.assertIn("2 changed entries", text)

    def test_group_headings_match_the_board_through_the_list_projection(self) -> None:
        for heading in GROUPS["headings"]:
            with self.subTest(heading=heading):
                payload = {key: value for key, value in PAYLOAD.items() if key != "window_hours"}
                labels = heading["labels"]
                payload.update({key: value for key, value in heading.items() if key != "labels"})
                lines = self.render(terminal_sessions.list_payload(payload))
                self.assertLess(lines.index(labels[0]), lines.index(labels[1]))

    def test_a_reader_can_tell_idle_without_a_stop_from_missing_state(self) -> None:
        for fields, words in (
            ({}, "State not published"),
            ({"state": "idle"}, "Idle, no finished turn seen"),
            ({"state": "idle", "finished_at": 123}, "Quiet"),
        ):
            with self.subTest(fields=fields):
                payload = dict(
                    PAYLOAD,
                    sessions=[
                        dict(fields, harness="claude", sid="s", project="demo", title="Inspect")
                    ],
                )
                self.assertIn(
                    words, "\n".join(self.render(terminal_sessions.list_payload(payload)))
                )

    def test_a_reader_never_sees_a_finished_turn_described_as_unseen(self) -> None:
        for stop in ("finished_at", "turn_end_at"):
            with self.subTest(stop=stop):
                row = {
                    "harness": "claude",
                    "sid": "s",
                    "project": "demo",
                    "state": "idle",
                    stop: 123,
                }
                payload = terminal_sessions.list_payload(dict(PAYLOAD, sessions=[row]))
                text = "\n".join(self.render(payload))
                self.assertIn("Quiet", text)
                self.assertIn(
                    "Stop observed"
                    if stop == "finished_at"
                    else "Turn stop in Claude Code's transcript",
                    text,
                )
                self.assertNotIn("Idle, no finished turn seen", text)

    def test_a_row_keeps_the_board_absences_and_declared_child_wording(self) -> None:
        fixture = json.loads((FIXTURES / "declared-sessions.json").read_text(encoding="utf-8"))
        payload = fixture["payload"]
        payload["sessions"].append(
            {
                "sid": "scan",
                "harness": "gemini",
                "project": "demo",
                "title": "Scan-only notes",
                "state": "idle",
                "acquisition": "scan-only",
            }
        )
        text = "\n".join(self.render(terminal_sessions.list_payload(payload)))
        self.assertIn('Waiting on child "Check build"', text)
        self.assertIn("Child of Coordinate release", text)
        self.assertIn("Idle, no finished turn seen", text)
        self.assertIn("Read by scanning: no turn end can be observed here", text)
        self.assertNotIn("helper", text.lower())

    def test_a_reader_sees_the_boards_progress_mark_or_word(self) -> None:
        sid = "f6a7b8c9"  # The board already recorded a departure for this row.
        words = {"Out of date", "Goal too vague to check", *DEPARTURES.values()}
        for case in [*GROUPS["unpublishedProgress"], *GROUPS["publishedProgress"]]:
            with self.subTest(case=case["name"]):
                fields = {
                    key: value for key, value in case.items() if key not in ("name", "mark", "word")
                }
                payload = terminal_sessions.list_payload(with_rows(**{sid: fields}))
                text = self.render(payload)
                self.assertEqual(
                    [f"  {word}" for word in (case.get("word"), case["mark"]) if word],
                    [line for line in text if line.strip() in words],
                )
                self.assertNotIn("Drift ·", "\n".join(text))
        for token in (*DEPARTURES, "out-of-date", "goal-unclear"):
            with self.subTest(harness="codex", token=token):
                source = with_rows(**{sid: {"harness": "codex", "stored_progress": token}})
                (row,) = [row for row in terminal_sessions.board(source).active if row.sid == sid]
                self.assertIsNone(row.drift)
                text = self.render(terminal_sessions.list_payload(source))
                self.assertFalse(words.intersection(line.strip() for line in text))
        for token in ("none_or_low", "checked", "no-goal", "not_enough"):
            with self.subTest(token=token):
                self.assertTrue(
                    all(
                        row.drift is None
                        for row in terminal_sessions.board(
                            with_rows(**{sid: {"stored_progress": token}})
                        ).active
                    )
                )

    def test_annotation_availability_withholds_stored_progress_from_the_api_and_output(
        self,
    ) -> None:
        sid = "f6a7b8c9"
        source = with_rows(**{sid: {"stored_progress": "high"}})
        for availability in (
            {"annotate": False},
            {"annotate": True, "annotate_unreadable": "Annotations store could not be read."},
        ):
            with self.subTest(availability=availability):
                payload = source | availability
                self.assertNotIn("  Off course", self.render(payload))
                projected = terminal_sessions.list_payload(payload)
                row = next(row for row in projected["sessions"] if row["sid"] == sid)
                self.assertIsNone(row.get("stored_progress"))
                self.assertNotIn("  Off course", self.render(projected))

    def test_a_command_prints_only_for_a_claude_or_codex_row_with_a_valid_published_id(
        self,
    ) -> None:
        text = "\n".join(self.render())
        wanted = {row["command"] for group in ("active", "history") for row in EXPECTED[group]} - {
            ""
        }

        printed = set(re.findall(r"((?:claude --resume|codex resume) \S+)", text))

        self.assertEqual(wanted, printed)
        self.assertNotIn("-dangerous-token", text)
        self.assertEqual(0, text.count("--resume gem"))

    def test_a_row_without_a_published_id_prints_no_command(self) -> None:
        payload = with_rows(a1b2c3d4={"resume_id": None})

        self.assertNotIn("a1b2c3d4-", "\n".join(self.render(payload)))

    def test_a_quiet_row_says_how_long_ago_it_was_last_active_by_the_payload_clock(self) -> None:
        text = "\n".join(self.render())

        self.assertIn("last active 1 minute ago", text)

    def test_an_ended_row_says_how_long_ago_it_ended_and_a_working_row_states_no_duration(
        self,
    ) -> None:
        lines = self.render()

        self.assertTrue(any("ended 30 minutes ago" in line for line in lines))
        working = lines.index(next(x for x in lines if "Wire the parser" in x))
        self.assertNotRegex(
            "\n".join(lines[working : working + 4]),
            r"\b\d+(?:[smhd]| (?:seconds?|minutes?|hours?|days?))\b",
        )

    def test_an_end_age_uses_whole_units_and_skips_a_zero_remainder(self) -> None:
        for seconds, words in (
            (0, "0 seconds"),
            (1, "1 second"),
            (60, "1 minute"),
            (3600, "1 hour"),
            (86400, "1 day"),
            (90000, "1 day 1 hour"),
        ):
            with self.subTest(seconds=seconds):
                payload = {
                    "generated": 100000,
                    "sessions": [
                        {
                            "harness": "claude",
                            "sid": "end",
                            "project": "p",
                            "ended_at": 100000 - seconds,
                        },
                    ],
                }
                self.assertIn(f"ended {words} ago", "\n".join(self.render(payload)))

    def test_a_board_with_no_active_or_recent_rows_says_so_in_the_boards_own_sentences(
        self,
    ) -> None:
        payload = {**PAYLOAD, "sessions": [], "asks": []}

        text = "\n".join(self.render(payload))

        self.assertIn("No exact session has active evidence right now.", text)
        self.assertIn("No recent-history rows in this payload.", text)

    def test_annotations_off_prints_the_boards_sentence_where_a_goal_would_be(self) -> None:
        payload = {**PAYLOAD, "annotate": False}

        self.assertIn("Annotations off", "\n".join(self.render(payload)))

    def test_the_listing_never_says_unread_and_names_stop_observed_instead(self) -> None:
        text = "\n".join(self.render())

        self.assertNotIn("unread", text.lower())
        self.assertIn("Stop observed", text)

    def test_a_board_missing_every_optional_field_still_prints_each_row(self) -> None:
        payload = {"sessions": [{"harness": "claude", "sid": "x"}, {"harness": 3}, "junk"]}

        text = "\n".join(terminal_sessions.render_sessions(payload))

        self.assertIn("Title not published", text)


class CheckoutReadingRenderTest(unittest.TestCase):
    """The words for an ended session's uncommitted work, which the board says too."""

    def render(
        self, *, names: list[str] | None = None, age: float = 0.0, state: str = "read", **row: Any
    ) -> str:
        generated = PAYLOAD["generated"]
        sid = next(r["sid"] for r in PAYLOAD["sessions"] if r.get("ended_at"))
        row.setdefault("dirty", True)
        row.setdefault("changed", 1)
        payload = with_rows(
            **{sid: {**row, "git_reading": {"read_at": generated - age, "state": state}}}
        )
        harness = next(r["harness"] for r in payload["sessions"] if r["sid"] == sid)
        if names:
            payload["checkout_files"] = [{"harness": harness, "sid": sid, "names": names}]
        lines = terminal_sessions.render_sessions(terminal_sessions.list_payload(payload))
        return "\n".join(lines)

    def test_a_reader_sees_one_changed_entry_named(self) -> None:
        self.assertIn(
            "Session ended with uncommitted work \u00b7 1 changed entry: notes.txt\n",
            self.render(names=["notes.txt"]) + "\n",
        )

    def test_a_reader_sees_the_first_files_and_how_many_more(self) -> None:
        self.assertIn(
            "\u00b7 5 changed entries: a.txt, b.py, c.md and 2 more\n",
            self.render(changed=5, names=["a.txt", "b.py", "c.md"]) + "\n",
        )

    def test_a_file_name_cannot_recolour_the_readers_terminal(self) -> None:
        self.assertNotIn("\x1b", self.render(names=["a\x1b[31mb.txt"]))

    def test_a_reader_is_told_how_old_an_unreadable_checkouts_reading_is(self) -> None:
        self.assertIn(
            "1 changed entry: notes.txt \u00b7 the checkout could not be read; last read 3 hours ago",
            self.render(names=["notes.txt"], age=10_800, state="unreadable"),
        )

    def test_a_reader_is_told_when_a_reading_is_no_longer_current(self) -> None:
        self.assertIn(
            "2 changed entries \u00b7 read 5 minutes ago", self.render(changed=2, age=300)
        )

    def test_a_reader_is_told_a_gone_checkout_is_gone_and_nothing_more(self) -> None:
        text = self.render(dirty=None, changed=None, state="gone")
        self.assertIn("Session ended; checkout no longer there", text)
        self.assertNotIn("Session ended with uncommitted work", text)
        self.assertNotIn("saved", text)


class SessionsPrintableTest(unittest.TestCase):
    def test_escape_sequences_and_bidi_controls_are_gone_from_every_printed_value(self) -> None:
        for field in ("title", "annotation_goal", "project", "state_detail"):
            payload = with_rows(a1b2c3d4={field: NASTY})
            with self.subTest(field=field):
                text = "\n".join(terminal_sessions.render_sessions(payload))

                self.assertNotIn(ESC, text)
                self.assertNotIn("\x07", text)
                self.assertNotIn("\x00", text)
                self.assertNotIn("\x9b", text)
                self.assertNotRegex(text, "[\u202a-\u202e\u2066-\u2069]")
                self.assertNotIn("52;c;QUJD", text)

    def test_a_question_and_a_wait_reason_pass_through_the_same_filter(self) -> None:
        payload = copy.deepcopy(PAYLOAD)
        payload["asks"][0]["question"] = NASTY
        payload["asks"][0]["options"] = [NASTY]
        payload["asks"][1]["question"] = NASTY
        for row in payload["sessions"]:
            row["state_detail"] = NASTY

        text = "\n".join(
            terminal_sessions.render_waiting(payload, port=4553, exclude=None, nothing=NOTHING)
        )

        self.assertNotIn(ESC, text)
        self.assertNotRegex(text, "[\u202a-\u202e\u2066-\u2069\x00\x07\x08\x9b]")
        self.assertIn("plain", text)

    def test_printable_drops_whole_sequences_and_keeps_readable_text(self) -> None:
        got = terminal_sessions.printable(NASTY)

        self.assertEqual("plain red evil tail second line", got)

    def test_printable_collapses_line_breaks_and_tabs_to_single_spaces(self) -> None:
        self.assertEqual("a b c", terminal_sessions.printable("a\r\nb\t\tc"))

    def test_printable_accepts_anything_a_payload_may_carry(self) -> None:
        self.assertEqual("", terminal_sessions.printable(None))
        self.assertEqual("3", terminal_sessions.printable(3))
        self.assertEqual("héllo ✓", terminal_sessions.printable("héllo ✓"))


class WaitingRenderTest(unittest.TestCase):
    def render(
        self, payload: dict[str, Any] | None = None, *, exclude: str | None = None
    ) -> list[str]:
        return terminal_sessions.render_waiting(
            payload or PAYLOAD, port=4553, exclude=exclude, nothing=NOTHING
        )

    def block(self, lines: list[str], needle: str) -> str:
        start = next(i for i, line in enumerate(lines) if needle in line)
        end = next(
            (i for i in range(start + 1, len(lines)) if lines[i] and not lines[i].startswith(" ")),
            len(lines),
        )
        return "\n".join(lines[start:end])

    def test_a_held_question_shows_the_question_the_options_the_age_and_the_board_url(self) -> None:
        block = self.block(self.render(), "Choose the retry plan")

        self.assertIn("Approve the retry plan?", block)
        self.assertIn("2 published options", block)
        self.assertIn("Waiting 4 minutes", block)
        self.assertIn(
            "http://127.0.0.1:4553/#n=session:alpha-app:claude:b2c3d4e5&from=attention", block
        )
        self.assertIn("claude --resume b2c3d4e5-", block)

    def test_a_wait_with_no_question_says_what_the_harness_published_and_how_long(self) -> None:
        block = self.block(self.render(), "Review the schema")

        self.assertIn("waiting on a permission prompt", block)
        self.assertIn("Waiting 1 hour 1 minute", block)
        self.assertNotIn("#n=session", block)

    def test_an_unconfirmed_wait_carries_the_boards_caution(self) -> None:
        block = self.block(self.render(), "Review the schema")

        self.assertIn(
            "Unconfirmed: no positive observation in 5 minutes; prompt may still be standing", block
        )

    def test_a_wait_with_no_published_words_says_the_state_was_reported(self) -> None:
        payload = with_rows(c3d4e5f6={"state_detail": ""})

        block = self.block(self.render(payload), "Review the schema")

        self.assertIn("Needs-input state reported", block)

    def test_a_question_nobody_owns_points_at_the_attention_screen_alone(self) -> None:
        block = self.block(self.render(), "Which environment should this deploy to?")

        self.assertIn("http://127.0.0.1:4553/#n=attention", block)
        self.assertNotIn("#n=session", block)

    def test_the_board_url_percent_encodes_every_part_as_the_page_does(self) -> None:
        payload = with_rows(b2c3d4e5={"project": "a b/c:é"})
        payload["asks"][0]["project"] = "a b/c:é"

        text = "\n".join(self.render(payload))

        self.assertIn("#n=session:a%20b%2Fc%3A%C3%A9:claude:b2c3d4e5&from=attention", text)

    def test_the_list_is_in_the_order_the_attention_queue_draws_it(self) -> None:
        lines = self.render()
        titles = [
            "Choose the retry plan",
            "Which environment should this deploy to?",
            "Ended while it still asked for input",
            "Review the schema",
            "Document the endpoint",
        ]

        positions = [next(i for i, x in enumerate(lines) if title in x) for title in titles]

        self.assertEqual(sorted(positions), positions)

    def test_the_oldest_question_comes_first_and_a_wait_with_a_stamp_before_one_without(
        self,
    ) -> None:
        payload = copy.deepcopy(PAYLOAD)
        payload["asks"][1]["age_sec"] = 900
        for row in payload["sessions"]:
            if row["sid"] == "c3d4e5f6":
                row["blocked_since"] = None

        lines = self.render(payload)

        def at(text: str) -> int:
            return next(i for i, line in enumerate(lines) if text in line)

        self.assertLess(at("Which environment"), at("Choose the retry plan"))
        self.assertLess(at("Document the endpoint"), at("Review the schema"))
        self.assertIn("Wait duration not published", self.block(lines, "Review the schema"))

    def test_an_ended_session_the_board_hides_behind_a_risk_row_is_not_listed(self) -> None:
        self.assertNotIn("Ended dirty while it asked for input", "\n".join(self.render()))

    def test_an_ended_session_is_hidden_for_a_stuck_signal_and_not_for_an_open_launch(self) -> None:
        loop = {"errors": 3, "failures": 5}
        launch = {
            "delegated_launches": 2,
            "delegated_unpaired": 1,
            "delegated_quiet_since": 1_899_999_000.0 - 4000,
        }
        payload = with_rows(a7b8c9d0={"loop": loop})
        self.assertNotIn("Ended while it still asked for input", "\n".join(self.render(payload)))
        payload = with_rows(a7b8c9d0={"loop": {**loop, "recovered": True}})
        self.assertIn("Ended while it still asked for input", "\n".join(self.render(payload)))
        payload = with_rows(a7b8c9d0=launch)
        self.assertIn("Ended while it still asked for input", "\n".join(self.render(payload)))

    def test_the_caller_is_not_listed_when_the_command_runs_inside_a_session(self) -> None:
        text = "\n".join(self.render(exclude="b2c3d4e5-11111111-2222-4333-8444-555500000002"))

        self.assertNotIn("Choose the retry plan", text)
        self.assertIn("Review the schema", text)

    def test_nothing_waiting_says_so_and_states_the_coverage_gap_and_never_all_clear(self) -> None:
        payload = {**PAYLOAD, "sessions": [], "asks": []}

        lines = self.render(payload)
        text = "\n".join(lines)

        self.assertEqual(NOTHING, lines[0])
        self.assertIn("0 of 0 sessions report block state · 0 unknown · ends unobservable", text)
        self.assertIn("Gemini CLI: Waits not reported", text)
        for word in ("all clear", "All clear", "nothing to do", *PROGRESS["levels"].values()):
            self.assertNotIn(word, text)

    def test_the_coverage_line_is_derived_from_the_rows_and_never_authored(self) -> None:
        text = "\n".join(self.render())

        self.assertIn(EXPECTED["coverage"], text)
        for line in EXPECTED["unreported"]:
            self.assertIn(line, text)

    def test_a_harness_whose_source_could_not_be_read_is_named_with_that_reason(self) -> None:
        payload = copy.deepcopy(PAYLOAD)
        payload["harnesses"][2]["error"] = "store unreadable"
        payload["sessions"] = [r for r in payload["sessions"] if r["harness"] != "gemini"]
        payload["asks"] = []

        text = "\n".join(self.render(payload))

        self.assertIn("Gemini CLI: Harness source could not be read", text)

    def test_ends_unobservable_replaces_the_end_count_when_the_payload_says_so(self) -> None:
        payload = {**PAYLOAD, "ends_observable": True}

        self.assertIn("ends observed on 3 sessions", "\n".join(self.render(payload)))

    def test_the_coverage_line_prints_whenever_something_is_waiting_too(self) -> None:
        self.assertIn("report block state", "\n".join(self.render()))


HOSTILE = "\x1b]52;c;QUJD\x07\x1b[31m\u202e\u2066x\x00"


def assert_clean(test: unittest.TestCase, text: str) -> None:
    test.assertNotIn(ESC, text)
    test.assertNotRegex(text, "[\u202a-\u202e\u2066-\u2069\x00\x07\x08\x9b]")
    test.assertNotIn("52;c;QUJD", text)


class CoverageTextTest(unittest.TestCase):
    def hostile_payload(self) -> dict[str, Any]:
        payload = copy.deepcopy(PAYLOAD)
        payload["harnesses"][2]["label"] = HOSTILE
        payload["harnesses"].append(
            {"key": HOSTILE, "label": "", "reports_needs_input": False, "discovered": True}
        )
        payload["harnesses"].append(
            {"key": "x", "label": HOSTILE, "error": HOSTILE, "reports_needs_input": True}
        )
        return payload

    def test_a_hostile_harness_label_or_key_survives_neither_listing(self) -> None:
        payload = self.hostile_payload()

        sessions = "\n".join(terminal_sessions.render_sessions(payload))
        waiting = "\n".join(
            terminal_sessions.render_waiting(payload, port=4553, exclude=None, nothing=NOTHING)
        )

        assert_clean(self, sessions)
        assert_clean(self, waiting)
        self.assertIn("Waits not reported", waiting)

    def test_a_label_that_is_nothing_but_controls_falls_back_to_a_plain_name(self) -> None:
        payload = copy.deepcopy(PAYLOAD)
        payload["harnesses"][2]["label"] = "\x1b[31m\x00"
        payload["harnesses"][2]["key"] = "\x00"

        waiting = "\n".join(
            terminal_sessions.render_waiting(payload, port=4553, exclude=None, nothing=NOTHING)
        )

        self.assertIn("Harness not published: Waits not reported", waiting)


class AbsurdNumbersTest(unittest.TestCase):
    HUGE = 10**400

    def renders(self, payload: dict[str, Any]) -> tuple[list[str], list[str]]:
        return (
            terminal_sessions.render_sessions(payload),
            terminal_sessions.render_waiting(payload, port=4553, exclude=None, nothing=NOTHING),
        )

    def test_an_integer_too_big_for_a_float_is_no_number_at_all(self) -> None:
        self.assertIsNone(terminal_sessions._num(self.HUGE))
        self.assertIsNone(terminal_sessions._num(-self.HUGE))
        self.assertEqual(3.0, terminal_sessions._num(3))

    def test_a_huge_generated_stamp_is_absent_and_both_listings_still_print(self) -> None:
        payload = {**PAYLOAD, "generated": self.HUGE}

        sessions, waiting = self.renders(payload)

        self.assertIn("Right now", sessions)
        self.assertIn("Waiting on you", waiting)

    def test_a_huge_legacy_departure_time_does_not_print_a_mark(self) -> None:
        payload = with_rows(f6a7b8c9={"departures": [{"at": self.HUGE, "revision": 1}]})

        sessions, _ = self.renders(payload)

        self.assertNotIn("Drift ·", sessions)

    def test_a_huge_loop_error_count_prints_both_listings(self) -> None:
        payload = with_rows(a7b8c9d0={"loop": {"errors": self.HUGE, "failures": self.HUGE}})

        sessions, waiting = self.renders(payload)

        self.assertIn("Right now", sessions)
        self.assertNotIn("Ended while it still asked for input", "\n".join(waiting))


class SortOrderTest(unittest.TestCase):
    # Pinned to what the board's `localeCompare(..., 'en')` gives, taken from node
    # (`names.sort((a, b) => a.localeCompare(b, 'en'))`) and not from this module.
    NAMES = ("Zeta", "alpha", "Beta", "_tmp", "app-2", "Alpha")
    BOARD_ORDER = ("_tmp", "alpha", "Alpha", "app-2", "Beta", "Zeta")

    def test_waiting_sessions_sort_by_project_the_way_the_board_compares_text(self) -> None:
        sessions = [
            {
                "harness": "claude",
                "sid": f"s{i}",
                "project": name,
                "title": f"t{i}",
                "state": "needs_input",
            }
            for i, name in enumerate(self.NAMES)
        ]
        payload = {"generated": 1000.0, "harnesses": [{"key": "claude"}], "sessions": sessions}

        lines = terminal_sessions.render_waiting(payload, port=4553, exclude=None, nothing=NOTHING)

        got = [m.group(1) for line in lines if (m := re.match(r"claude  (\S+)  t\d", line))]
        self.assertEqual(list(self.BOARD_ORDER), got)


if __name__ == "__main__":
    unittest.main()
