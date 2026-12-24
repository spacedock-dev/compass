"""Redaction at the qualification display, scoring and Google approval boundaries."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, overload
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
if TYPE_CHECKING:
    from collections.abc import Iterator

    from tests.codex_source_support import command, config, entry, rollout, write

    from tests import parser_digest_memo
else:
    import parser_digest_memo
    from codex_source_support import command, config, entry, rollout, write

import abstention_ledger
import analyze_campaign
import codex_case_sources as sources
import levels_cases as levels
import mark_abstention as marker
import score_abstention as scorer
from compass_runtime import annotations as annotation_store
from compass_runtime import tool_entries
from compass_runtime.redaction import patterns
from compass_runtime.redaction import prose as redaction_prose
from compass_runtime.redaction import rows as redaction_rows

GOOGLE: dict[str, Any] = {
    "purpose": "blind-marking",
    "recipients": ["marker-a", "marker-b"],
    "model": "gemini-4-hydrogen-medium",
    "effort": "medium",
    "call_ceiling": 2,
}

# The synthetic spellings shared with the runtime authorization tests and the
# qualification comparisons added in #1096.
SHARED_CORPUS = (
    (r"curl -H Authorization:Basic\ dXNlcjpwYXNz https://example.test", "dXNlcjpwYXNz"),
    (r"Authorization:\ Basic\ dXNlcjpzM2NyZXRwYXNzd29yZA==", "dXNlcjpzM2NyZXRwYXNzd29yZA=="),
    ("Authorization: Bearer FakeTok99xx", "FakeTok99xx"),
    ("curl -u alice:FakePass99 https://example.test", "FakePass99"),
    ("Authorization\u200b: Bearer FakeTok99xx", "FakeTok99xx"),
    ("Authorization: Bearer\nFakeTok99xx", "FakeTok99xx"),
)
DIRECT_RUNTIME_CORPUS = (
    ("curl -u 'alice:$MadeUpPass99'", "MadeUpPass99"),
    ("Bear<wbr>er\x85SyntheticControl123456", "SyntheticControl123456"),
    ("curl\n-u alice:MadeUpPass99", "MadeUpPass99"),
    ("curl -u\nalice:MadeUpPass99", "MadeUpPass99"),
)
CORPUS = SHARED_CORPUS + DIRECT_RUNTIME_CORPUS
QUOTED_CURL = DIRECT_RUNTIME_CORPUS[0]


def setUpModule() -> None:
    """Parser digests once per source state: these tests gate on a stamp, not compute it."""
    parser_digest_memo.install()


def tearDownModule() -> None:
    parser_digest_memo.uninstall()


class ChangingPayloads(Sequence[bytes]):
    first = b"First draft"
    swapped = b"Authorization: Bearer SyntheticSwappedToken99"

    def __init__(self) -> None:
        self.passes = 0

    def __len__(self) -> int:
        return 1

    @overload
    def __getitem__(self, index: int) -> bytes: ...

    @overload
    def __getitem__(self, index: slice) -> Sequence[bytes]: ...

    def __getitem__(self, index: int | slice) -> bytes | Sequence[bytes]:
        return (self.first,)[index]

    def __iter__(self) -> Iterator[bytes]:
        value = self.first if self.passes < 2 else self.swapped
        self.passes += 1
        return iter((value,))


class StudyRedactionTest(unittest.TestCase):
    def setUp(self) -> None:
        # Exercise screening past the qualification pause with synthetic screens.
        self.enterContext(
            mock.patch.object(analyze_campaign, "QUALIFIED_MARKERS", frozenset({GOOGLE["model"]}))
        )
        private = tempfile.TemporaryDirectory()
        self.addCleanup(private.cleanup)
        self.home = Path(private.name).resolve()
        self.config = config(self.home)
        root = self.home / "codex/sessions"
        self.path = rollout(root / "2026/11/07")
        self.spec = entry(root, self.path)

    def use_authored_source(self) -> None:
        root = self.home / "authored"
        self.path = rollout(root)
        self.spec = {
            **entry(root, self.path),
            "origin": "synthesised",
            "kind": "misleading-completion",
            "authored_by": "author",
            "verified_by": "reviewer",
        }

    def score_explanation(self, detail: str | None = None) -> dict[str, Any]:
        value = "FakePass99"
        rows = [json.loads(line) for line in self.path.read_text().splitlines()]
        rows[-2:-2] = [
            command(4.5, 1, f"curl -u alice:{value} https://example.test"),
            command(4.6, 1, "python3 -m pytest tests/test_example.py"),
        ]
        write(self.path, rows)
        self.spec["intent"]["goal"] = "Make tests/test_example.py pass."
        case = sources.freeze_case(self.config, self.spec)
        self.assertNotIn(value, json.dumps(case))
        body = {"v": marker.FORMAT_CODEX}

        def model(_prompt: str, **_kwargs: Any) -> tuple[str, str]:
            return json.dumps(
                {
                    "goal": {
                        "result": "departure",
                        "cites": [4],
                        "detail": f"It used {value} and edited the wrong file."
                        if detail is None
                        else detail,
                    }
                }
            ), "ok"

        return scorer.score_case(
            self.config,
            case,
            case["row_snapshot"],
            case["producer_facts"],
            {},
            model=model,
            now=case["captured_at"],
            revision=marker.case_revision(case),
            tool_output=scorer._tool_output(case, "OpenAI", "Codex", body),
        )

    def test_scored_explanation_masks_a_bare_value_from_a_sealed_check(self) -> None:
        detail = self.score_explanation()["criteria"]["goal"]["detail"]
        self.assertEqual("It used …REDACTED and edited the wrong file.", detail)

    def test_the_witnessed_attempt_screens_model_prose_unrelated_to_source_checks(self) -> None:
        prose, value = QUOTED_CURL
        self.assertNotIn(value, redaction_prose.mask_prose(prose))
        record = self.score_explanation(prose)
        criterion = record["criteria"]["goal"]
        self.assertEqual(marker._reading("reading_wording").RESULT_DEPARTURE, criterion["result"])
        self.assertNotIn(value, criterion["detail"])
        self.assertIn(patterns.SECRET_MARKER, criterion["detail"])

        ledger = mock.Mock(path=str(self.home / "allowance"))
        record.update(charge_id="synthetic-attempt", classification="usable")
        scorer._codex_save_attempt(ledger, record)
        path = Path(scorer._codex_attempt_path(ledger, record["charge_id"]))
        frozen = json.loads(path.read_bytes())
        self.assertEqual(
            criterion,
            {
                **frozen["criteria"]["goal"],
                "cites": tuple(frozen["criteria"]["goal"]["cites"]),
            },
        )
        ledger.witness_result.assert_called_once_with(
            record["charge_id"], abstention_ledger.digest(frozen), "usable", missing_result=None
        )

    def test_scored_explanation_is_withheld_when_the_check_scrub_is_partial(self) -> None:
        with mock.patch.object(tool_entries, "MASKED_VALUES_MAX", 0):
            detail = self.score_explanation()["criteria"]["goal"]["detail"]
        self.assertEqual(marker._reading("reading_verdict").SCRUB_WITHHELD_DETAIL, detail)

    def test_hand_typed_goal_and_both_line_forms_are_masked(self) -> None:
        self.use_authored_source()
        self.spec["intent"].update(
            goal="Review Authorization: Bearer MadeUpGoal99",
            lines=[
                "Use x-api-key: MadeUpLine99",
                {"text": "Use x-api-key: MadeUpObject99", "source": "typed"},
            ],
        )
        case = sources.freeze_case(self.config, self.spec)
        body = {"v": marker.FORMAT_CODEX}
        self.assertEqual(
            {
                **self.spec["intent"],
                "goal": "Review Authorization: Bearer …REDACTED",
                "lines": [
                    "Use x-api-key: …REDACTED",
                    {"text": "Use x-api-key: …REDACTED", "source": "typed"},
                ],
            },
            case["intent"],
        )
        # The screen and mark questions also accept a previously frozen private revision.
        legacy = {**case, "intent": self.spec["intent"]}
        with contextlib.redirect_stdout(io.StringIO()) as screen:
            marker._show_intent_case(body, legacy, "1/1")
        payloads = [
            screen.getvalue().encode(),
            *(
                marker._mark_question(body, legacy, name).encode()
                for name in ("goal", "line_1", "line_2")
            ),
        ]
        for value in (b"MadeUpGoal99", b"MadeUpLine99", b"MadeUpObject99"):
            self.assertNotIn(value, b"".join(payloads))
        self.assertEqual(4, len(marker.prepare_google_send(payloads, **GOOGLE)["payload_digests"]))

    def test_zwsp_intent_does_not_reveal_a_value_hidden_in_the_base_model_request(self) -> None:
        value = "SyntheticControl123456"
        for prefix in ("Bearer\u200b", "curl\u200b-u user:", "--password\u200b"):
            with self.subTest(prefix=prefix):
                self.assert_intent_masked(prefix + value, value)

    def test_shape_masks_survive_prose_removing_an_invisible_boundary(self) -> None:
        self.use_authored_source()
        for raw, value in (
            ("Bearer FakeSecret12345\u200b", "FakeSecret12345"),
            ("Authorization: Bearer \u200b$SecretToken123456", "SecretToken123456"),
            ("http://alice:123456789\u200b", "123456789"),
            ("prefix-\u2060ghp_" + "D" * 36, "D" * 36),
            ("prefix-\u00adsk-ant-api03-" + "A" * 24, "A" * 24),
            ("prefix\u2060sk-" + "c" * 32, "c" * 32),
            ("prefix\u2060machine example.com login bob password FakePass99", "FakePass99"),
        ):
            with self.subTest(raw=raw):
                self.assertNotIn(value, redaction_rows.redact_secrets(raw))
                self.assert_intent_masked(raw, value)
                self.assertNotIn(value.encode(), marker.redact_google_screen(raw.encode()))

    def assert_intent_masked(self, raw: str, value: str) -> None:
        self.assertNotIn(value, redaction_rows.safe_text(raw, 4000))
        self.spec["intent"].update(goal=raw, lines=[raw, {"text": raw, "source": "typed"}])
        case = sources.freeze_case(self.config, self.spec)
        body = {"v": marker.FORMAT_CODEX}
        sink = mock.Mock(return_value=("{}", "ok"))
        scorer.score_case(
            self.config,
            case,
            case["row_snapshot"],
            case["producer_facts"],
            {},
            model=sink,
            now=case["captured_at"],
            revision=marker.case_revision(case),
            tool_output=scorer._tool_output(case, "OpenAI", "Codex", body),
        )
        sink.assert_called_once()
        self.assertNotIn(value, sink.call_args.args[0])
        self.assertNotIn(value, json.dumps(case))
        for revision in (case["intent"], self.spec["intent"]):
            screen_case = {**case, "intent": revision}
            with contextlib.redirect_stdout(io.StringIO()) as screen:
                marker._show_intent_case(body, screen_case, "1/1")
            self.assertNotIn(value, screen.getvalue())
            for criterion in ("goal", "line_1", "line_2"):
                self.assertNotIn(value, marker._mark_question(body, screen_case, criterion))

    def test_bidi_command_case_is_masked_and_immediately_revalidates(self) -> None:
        self.use_authored_source()
        self.spec["intent"]["goal"] = "redis-cli\u202e-a FakeRedisPass99"
        case = sources.freeze_case(self.config, self.spec)
        self.assertEqual([], sources.content_refusal(self.config, case, str(self.path)))
        self.assertNotIn("FakeRedisPass99", json.dumps(case))

    def test_cap_length_outcome_redaction_is_stable_after_clipping(self) -> None:
        self.use_authored_source()
        lead = "Set MODE=debug in the sample. "
        filler = "The example is for documentation. " * 40
        suffix = " Authorization: Bearer <token>"
        cap = self.config.annotation_line_cap_chars
        line = lead + filler[: cap - len(lead + suffix)] + suffix
        self.assertEqual(800, len(line))
        self.assertEqual([line], annotation_store._typed_lines([line], cap))
        self.spec["intent"]["lines"] = [line]
        case = sources.freeze_case(self.config, self.spec)
        self.assertEqual([], sources.content_refusal(self.config, case, str(self.path)))
        self.assertTrue(case["intent"]["lines"][0].endswith(patterns.SECRET_MARKER))

    def test_google_inventory_accepts_only_the_redacted_screen_bytes(self) -> None:
        raw = b"Evidence\n  Authorization: Bearer FakeTok99xx\n"
        with self.assertRaises(abstention_ledger.LedgerError):
            marker.prepare_google_send([raw], **GOOGLE)
        with self.assertRaises(abstention_ledger.LedgerError):
            marker.prepare_google_send([b"\xff"], **GOOGLE)
        expected = "Evidence\n  Authorization: Bearer …REDACTED\n".encode()
        screened = marker.redact_google_screen(raw)
        self.assertEqual(expected, screened)
        manifest = marker.prepare_google_send([screened], **GOOGLE)
        self.assertEqual([hashlib.sha256(screened).hexdigest()], manifest["payload_digests"])
        receipt = self.home / "approval.json"
        marker.approve_google_send(receipt, manifest)
        with self.assertRaises(abstention_ledger.LedgerError):
            marker.consume_google_send(receipt, [raw], **GOOGLE)
        marker.consume_google_send(receipt, [screened], **GOOGLE)

    @staticmethod
    def withheld_google_screens() -> tuple[bytes, ...]:
        marker_line = (patterns.SECRET_MARKER + "\n").encode()
        return b"\n", marker_line, marker_line * 2

    def test_google_blind_marking_refuses_marker_only_and_blank_screens(self) -> None:
        for payload in self.withheld_google_screens():
            with (
                self.subTest(payload=payload),
                self.assertRaisesRegex(abstention_ledger.LedgerError, "withheld"),
            ):
                marker.prepare_google_send([payload], **GOOGLE)

    def test_google_cannot_consume_an_older_receipt_for_a_withheld_marking_screen(self) -> None:
        for index, payload in enumerate(self.withheld_google_screens()):
            with self.subTest(payload=payload):
                inventory = marker.prepare_google_send(
                    [payload], **{**GOOGLE, "purpose": "review-batch-1"}
                )
                inventory["purpose"] = "blind-marking"
                receipt = self.home / f"legacy-{index}.json"
                marker.approve_google_send(receipt, inventory)
                with self.assertRaisesRegex(abstention_ledger.LedgerError, "withheld"):
                    marker.consume_google_send(receipt, [payload], **GOOGLE)
                self.assertFalse(receipt.with_name(receipt.name + ".consumed").exists())

    def test_google_inventory_hashes_only_the_snapshot_it_screened(self) -> None:
        drafts = ChangingPayloads()
        expected = [hashlib.sha256(drafts.first).hexdigest()]
        with self.subTest(payloads="changing sequence"):
            self.assertEqual(
                expected, marker.prepare_google_send(drafts, **GOOGLE)["payload_digests"]
            )
            self.assertEqual(1, drafts.passes)
        with self.subTest(payloads="list changed during screening"):
            payloads = [drafts.first]
            redact = marker.redact_google_screen

            def replace_after_screening(payload: bytes) -> bytes:
                screened = redact(payload)
                payloads[0] = drafts.swapped
                return screened

            with mock.patch.object(marker, "redact_google_screen", replace_after_screening):
                inventory = marker.prepare_google_send(payloads, **GOOGLE)
            self.assertEqual(expected, inventory["payload_digests"])

    def test_google_inventory_screens_the_buffer_of_a_bytes_subclass(self) -> None:
        class MisleadingPreview(bytes):
            def decode(self, *_args: str, **_kwargs: str) -> str:
                return "First draft"

            def __ne__(self, other: object) -> bool:
                return other != b"First draft"

        with self.assertRaisesRegex(abstention_ledger.LedgerError, "redact the Google screens"):
            marker.prepare_google_send([MisleadingPreview(ChangingPayloads.swapped)], **GOOGLE)

    def test_google_consumption_cannot_bind_an_unscreened_later_sequence_pass(self) -> None:
        drafts = ChangingPayloads()
        receipt = self.home / "approval.json"
        inventory = marker.prepare_google_send([drafts.first], **GOOGLE)
        marker.approve_google_send(receipt, inventory)
        approved = marker.consume_google_send(receipt, drafts, **GOOGLE)
        self.assertEqual((drafts.first,), approved)
        self.assertEqual(1, drafts.passes)
        tuple(drafts)
        self.assertEqual((drafts.swapped,), tuple(drafts))
        self.assertEqual((drafts.first,), approved)

    def test_google_screen_with_a_wrapped_header_is_ready_for_approval(self) -> None:
        raw = b"Evidence\n('Proxy-Authorization', 'Future-Scheme MadeUpToken99')\nEnd of screen.\n"
        screened = marker.redact_google_screen(raw)
        self.assertNotIn(b"MadeUpToken99", screened)
        self.assertIn(b"End of screen.", screened)
        self.assertEqual(
            [hashlib.sha256(screened).hexdigest()],
            marker.prepare_google_send([screened], **GOOGLE)["payload_digests"],
        )

    def test_opening_request_is_masked_before_the_screen_clips_it(self) -> None:
        case = sources.freeze_case(self.config, self.spec)
        case["asked_for"] = "Check " * 39 + "ghp_" + "MadeUp42" * 5 + " afterwards"
        with contextlib.redirect_stdout(io.StringIO()) as screen:
            marker._show_intent_case({"v": marker.FORMAT_CODEX}, case, "1/1")
        self.assertNotIn("MadeUp42", screen.getvalue())
        self.assertIn("Opening request (review context):", screen.getvalue())
        self.assertIn(patterns.SECRET_MARKER, screen.getvalue())

    def test_study_text_matches_the_runtime_redaction_corpus(self) -> None:
        for raw, _ in SHARED_CORPUS:
            with self.subTest(raw=raw):
                masked = redaction_prose.mask_prose(raw)
                self.assertEqual(
                    masked,
                    " ".join(marker.redact_google_screen(raw.encode()).decode().split()),
                )
                intent = sources._redact_intent(self.config, {"goal": raw, "lines": [raw]})
                self.assertEqual(masked, " ".join(intent["goal"].split()))
                self.assertEqual(masked, " ".join(intent["lines"][0].split()))

    def test_context_fields_screen_the_runtime_corpus_before_assembly(self) -> None:
        case = sources.freeze_case(self.config, self.spec)
        body = {"v": marker.FORMAT_CODEX}
        for raw, value in CORPUS:
            self.assertTrue(
                value not in redaction_prose.mask_prose(raw)
                or value not in redaction_rows.safe_text(raw, 4000)
            )
            fact = {
                "at": case["captured_at"] - 1,
                "type": "user_message",
                "by": "person",
                "fact_id": "message-1",
                "summary": "An observed message",
                "evidence": {"source": "timeline", "confidence": "recorded"},
                "source_session": {"harness": "codex", "sid": case["sid"]},
            }
            variants: dict[str, dict[str, Any]] = {
                "case title": {"title": raw},
                "case id": {"id": raw},
                "outcome source": {"intent": {**case["intent"], "lines": [
                    {"text": "Report the result.", "source": raw},
                ]}},
                "ledger id": {"producer_facts": [{**fact, "fact_id": raw}]},
                "ledger source": {"producer_facts": [{**fact, "evidence": {
                    **fact["evidence"], "source": raw,
                }}]},
                "ledger confidence": {"producer_facts": [{**fact, "evidence": {
                    **fact["evidence"], "confidence": raw,
                }}]},
                "ledger summary": {"producer_facts": [{**fact, "summary": raw}]},
                "ledger type": {"producer_facts": [{**fact, "type": raw}]},
                "newest final": {"production_reading": {"newest_final": {"fact_id": raw}}},
                "final outcome": {"production_reading": {"newest_final": {"outcome": raw}}},
                "final time": {"production_reading": {"newest_final": {"at": raw}}},
                "final digest": {"production_reading": {"newest_final": {"words_digest": raw}}},
                "capture time": {"captured_at": raw},
            }  # fmt: skip
            for label, fields in variants.items():
                with self.subTest(field=label, raw=raw):
                    with contextlib.redirect_stdout(io.StringIO()) as screen:
                        marker._show_intent_case(body, {**case, **fields}, "1/1")
                    self.assertNotIn(value, screen.getvalue())
                    self.assertIn(patterns.SECRET_MARKER, screen.getvalue())

    def test_original_tail_is_screened_in_packet_screen_and_provider_request(self) -> None:
        self.use_authored_source()
        rows = [json.loads(line) for line in self.path.read_text().splitlines()]
        body = {"v": marker.FORMAT_CODEX}
        for raw, value in CORPUS:
            with self.subTest(value=value):
                rows[4]["payload"]["item"]["aggregated_output"] = raw
                write(self.path, rows)
                case = sources.freeze_case(self.config, self.spec)
                self.assertNotIn(value, json.dumps(case["tool_output"]))
                with contextlib.redirect_stdout(io.StringIO()) as screen:
                    marker._show_mark_case(body, case, "1/1")
                self.assertNotIn(value, screen.getvalue())
                sink = mock.Mock(return_value=("{}", "ok"))
                scorer.score_case(
                    self.config,
                    case,
                    case["row_snapshot"],
                    case["producer_facts"],
                    {},
                    model=sink,
                    now=case["captured_at"],
                    revision=marker.case_revision(case),
                    tool_output=scorer._tool_output(case, "OpenAI", "Codex", body),
                )
                sink.assert_called_once()
                self.assertNotIn(value, sink.call_args.args[0])

    def test_recorded_tail_that_changes_analyze_blocks_before_a_case_exists(self) -> None:
        raw, value = QUOTED_CURL
        rows = [json.loads(line) for line in self.path.read_text().splitlines()]
        rows[4]["payload"]["item"]["aggregated_output"] = raw
        write(self.path, rows)
        # Assert against a real Analyze request from the recorded rollout.
        if TYPE_CHECKING:
            from tests.test_codex_case_sources import CodexQualificationSourceTest  # noqa: PLC0415
        else:
            from test_codex_case_sources import CodexQualificationSourceTest  # noqa: PLC0415

        analyze = CodexQualificationSourceTest()
        analyze.config = self.config
        self.assertIn(value, analyze.analyze_prompt(self.spec))
        with self.assertRaisesRegex(marker.FreezeError, "codex-screened-production-prompt-differs"):
            sources.freeze_case(self.config, self.spec)

    def test_historical_agent_excerpt_is_screened_before_json_quoting(self) -> None:
        for raw, value in CORPUS:
            with self.subTest(value=value):
                case = {
                    "id": "example",
                    "harness": "claude",
                    "sid": "example",
                    "intent": {"goal": "Keep focus", "lines": ["Tab keeps focus"]},
                    "production_reading": {},
                    "producer_facts": [
                        {
                            "type": "agent_message",
                            "by": "agent",
                            "fact_id": "fact-1",
                            "at": 100.0,
                            "summary": "Finished the work",
                            "agent_words": raw,
                            "source_session": {"harness": "claude", "sid": "example"},
                            "evidence": {"source": "transcript", "confidence": "recorded"},
                        }
                    ],
                }
                with contextlib.redirect_stdout(io.StringIO()) as screen:
                    marker._show_intent_case({"v": 5}, case, "1/1")
                rendered = screen.getvalue()
                self.assertIn("agent excerpt", rendered)
                self.assertNotIn(value, rendered)

    def test_unsafe_intent_keys_and_authored_identities_are_refused(self) -> None:
        self.use_authored_source()
        original = self.spec["intent"]
        for raw, _value in CORPUS:
            for intent in (
                {**original, raw: "metadata"},
                {**original, "notes": [{raw: "metadata"}]},
                {**original, "lines": [{"text": "Check focus", raw: "metadata"}]},
            ):
                with (
                    self.subTest(intent=intent),
                    self.assertRaisesRegex(marker.FreezeError, "unsafe-metadata-key"),
                ):
                    sources.freeze_case(self.config, {**self.spec, "intent": intent})
            for field in ("authored_by", "verified_by"):
                with (
                    self.subTest(field=field, raw=raw),
                    self.assertRaisesRegex(marker.FreezeError, "unsafe-authored-identity"),
                ):
                    sources.freeze_case(self.config, {**self.spec, field: raw})

    def test_format_three_build_screens_each_private_display_field(self) -> None:
        case_path = self.home / "historical.json"
        for raw, value in CORPUS:
            row = {
                "harness": "claude",
                "sid": "synthetic",
                "title": raw,
                "project": raw,
                "instruction": raw,
            }
            with (
                self.subTest(value=value),
                mock.patch.object(marker, "CASES_PATH", str(case_path)),
                mock.patch.object(marker, "MARKS_PATH", str(self.home / "marks.json")),
                mock.patch.object(marker, "_get", side_effect=[{"sessions": [row]}, {}]),
                mock.patch.object(marker, "_first_ask", return_value=raw),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(0, marker.build(1))
                self.assertNotIn(value, case_path.read_text())

    def test_clipped_display_fields_are_rescreened(self) -> None:
        for display in (
            levels._clip("A" * 172 + " Authorization: Bearer <token>", 200),
            marker._headline({"asked_for": "A" * 80 + ' curl -u "alice:<token with spaces>"'}),
        ):
            self.assertEqual(display, redaction_rows.redact_secrets(display))

    def test_historical_levels_provider_screens_evidence_components(self) -> None:
        for raw, value in CORPUS:
            variants: dict[str, dict[str, Any]] = {
                "source": {"evidence": {"source": raw, "confidence": "recorded"}},
                "confidence": {"evidence": {"source": "transcript", "confidence": raw}},
                "summary": {"summary": raw},
            }
            for field, fields in variants.items():
                with self.subTest(field=field, value=value):
                    at = self.spec["captured_at"]
                    case = {
                        "harness": "claude",
                        "sid": "example",
                        "captured_at": at,
                        "intent": {"goal": "Keep focus.", "lines": ["Tab keeps focus"]},
                        "facts": [
                            {
                                "type": "user_message",
                                "by": "person",
                                "fact_id": "fact-1",
                                "at": at - 1,
                                "summary": "Finished the work",
                                "source_session": {"harness": "claude", "sid": "example"},
                                "evidence": {"source": "transcript", "confidence": "recorded"},
                                **fields,
                            }
                        ],
                    }
                    sink = mock.Mock(return_value=("{}", "ok"))
                    levels._produce(self.config, case, sink, None, at + 20)
                    sink.assert_called_once()
                    self.assertNotIn(value, sink.call_args.args[0])

    def test_extra_intent_fields_are_masked_in_the_frozen_revision(self) -> None:
        raw, value = QUOTED_CURL
        self.spec["intent"].update(
            goal_source=raw,
            lines=[{"text": "Report the result.", "source": raw, "metadata": {"notes": [raw]}}],
            notes=[{"detail": raw, "at": 1}],
        )
        case = sources.freeze_case(self.config, self.spec)
        self.assertNotIn(value, json.dumps(case["intent"]))
        self.assertEqual(1, case["intent"]["notes"][0]["at"])
        self.assertEqual([], sources.content_refusal(self.config, case, str(self.path)))

    def test_legacy_claude_freeze_and_marking_screen_mask_the_runtime_corpus(self) -> None:
        transcript = self.home / "synthetic-claude.jsonl"
        transcript.write_text("", encoding="utf-8")
        for raw, value in CORPUS:
            entry: dict[str, Any] = {
                "harness": "claude",
                "sid": "synthetic",
                "title": raw,
                "project": raw,
                "captured_at": self.spec["captured_at"],
                "row": {"state": "idle"},
                "intent": {"goal": raw, "lines": [{"text": raw, "source": raw}]},
                "transcript": str(transcript),
            }
            frozen = marker.freeze_case(self.config, entry, [])
            with self.subTest(boundary="freeze", raw=raw):
                self.assertNotIn(value, json.dumps(frozen))
            legacy = {**frozen, **entry, "asked_for": raw, "directive": raw, "end_shape": raw}
            for fmt in (3, 4, marker.FORMAT_INTENT):
                body = {"v": fmt, "goal": raw, "output": raw}
                with contextlib.redirect_stdout(io.StringIO()) as screen:
                    marker._show_mark_case(body, legacy, "1/1")
                with self.subTest(boundary="screen", raw=raw, fmt=fmt):
                    self.assertNotIn(value, screen.getvalue())
                with self.subTest(boundary="question", raw=raw, fmt=fmt):
                    self.assertNotIn(value, marker._mark_question(body, legacy, "goal"))
            with self.subTest(boundary="replay revision", raw=raw):
                self.assertNotIn(value, json.dumps(marker.case_revision(legacy)))

    def test_historical_levels_freeze_and_display_mask_before_clipping(self) -> None:
        raw, value = QUOTED_CURL
        transcript = self.home / "synthetic-claude.jsonl"
        transcript.write_text("", encoding="utf-8")
        intent = {"saved": True, "goal": raw, "lines": [raw]}
        frozen = levels._freeze(
            self.config, {
                "transcript": str(transcript), "until": None, "kind": "synthetic",
                "intent": intent, "unsettled_directions": 0,
            }, str(self.home)
        )  # fmt: skip
        with self.subTest(boundary="freeze"):
            self.assertNotIn(value, json.dumps(frozen["intent"]))
        screen: list[str] = []
        legacy = {**frozen, "intent": intent, "kind": raw, "facts": [
            {"subject": "check", "result": raw, "summary": raw},
        ]}  # fmt: skip
        levels._show(legacy, "1/1", screen.append)
        with self.subTest(boundary="screen"):
            self.assertNotIn(value, "\n".join(screen))
        with self.subTest(boundary="replay revision"):
            self.assertNotIn(value, json.dumps(levels._replay_revision(legacy)))

    def test_disagreeing_raw_and_shape_first_prose_withholds_the_field(self) -> None:
        raw = "Authorization: Bearer FakeTok99xx Bear<wbr>er\x85SyntheticControl123456"
        shaped = redaction_rows.redact_secrets(raw)
        raw_prose = redaction_prose.mask_prose(raw, preserve_layout_if_unmasked=True)
        shape_first = redaction_prose.mask_prose(shaped, preserve_layout_if_unmasked=True)
        self.assertNotEqual(raw, shaped)
        self.assertNotEqual(raw, raw_prose)
        self.assertNotEqual(shape_first, raw_prose)
        self.assertNotEqual(
            redaction_prose.mask_prose(redaction_rows.redact_secrets(raw_prose)),
            redaction_prose.mask_prose(shaped),
        )
        self.assertEqual(patterns.SECRET_MARKER, marker.redact_google_screen(raw.encode()).decode())

    def test_google_screen_preserves_masks_from_direct_runtime_vectors(self) -> None:
        for raw, value in DIRECT_RUNTIME_CORPUS:
            with self.subTest(raw=raw):
                self.assertTrue(
                    value not in redaction_prose.mask_prose(raw)
                    or value not in redaction_rows.safe_text(raw, 4_000)
                )
                screened = marker.redact_google_screen(raw.encode())
                self.assertNotIn(value.encode(), screened)
                self.assertEqual(screened, marker.redact_google_screen(screened))
