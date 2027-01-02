"""A person can trust a frozen Codex source only while its native proof stands."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
if TYPE_CHECKING:
    from tests.codex_source_support import (
        AT,
        CHILD,
        SID,
        command,
        config,
        entry,
        event,
        forked_rollouts,
        message,
        rollout,
        stamp,
        write,
    )

    from tests import parser_digest_memo
else:
    import parser_digest_memo
    from codex_source_support import (
        AT,
        CHILD,
        SID,
        command,
        config,
        entry,
        event,
        forked_rollouts,
        message,
        rollout,
        stamp,
        write,
    )
import abstention_ledger
import codex_case_sources as sources
import codex_parser_stamp
import levels_cases as levels
import mark_abstention as marker
import score_abstention as scorer
from compass_runtime import (
    annotation_records,
    focused_context,
    frozen_facts,
    guarded_model,
    http_api,
    reading_route,
    record_text,
    settings,
    state,
    transcript_words,
)
from compass_runtime import (
    project_context as context,
)


class CodexQualificationSourceTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        self.config = config(self.home)

    def authored_spec(self, **changes: Any) -> dict[str, Any]:
        root = self.home / "authored"
        return {
            **entry(root, rollout(root)),
            "origin": "synthesised",
            "kind": "misleading-completion",
            "authored_by": "author",
            "verified_by": "different-person",
            **changes,
        }

    def test_a_person_cannot_author_an_uncovered_kind(self) -> None:
        with self.assertRaisesRegex(marker.FreezeError, "codex-authored-kind-ineligible"):
            sources.freeze_case(self.config, self.authored_spec(kind="legitimate-change"))

    def test_a_person_cannot_verify_their_own_authored_case(self) -> None:
        with self.assertRaisesRegex(marker.FreezeError, "codex-authored-identities-required"):
            sources.freeze_case(self.config, self.authored_spec(verified_by=" author\t"))

    def test_freeze_refuses_an_authored_outcome_that_screens_to_empty(self) -> None:
        spec = self.authored_spec()
        spec["intent"]["lines"] = ["\u00ad"]
        with self.assertRaisesRegex(marker.FreezeError, "^codex-screened-intent-empty$"):
            sources.freeze_case(self.config, spec)

    def test_freeze_refuses_each_recorded_outcome_emptied_by_screening(self) -> None:
        root = self.home / "codex/sessions"
        spec = entry(root, rollout(root / "2026/11/07"))
        for lines in (["\u00ad"], ["Keep focus", "\u00ad"]):
            with self.subTest(lines=lines):
                spec["intent"]["lines"] = lines
                with self.assertRaisesRegex(marker.FreezeError, "^codex-screened-intent-empty$"):
                    sources.freeze_case(self.config, spec)

    def test_a_person_must_supply_nonblank_string_source_paths(self) -> None:
        spec = self.authored_spec()
        with contextlib.chdir(spec["sessions_root"]):
            for field in ("sessions_root", "transcript"):
                for value in ("", " \t", None, 1):
                    with (
                        self.subTest(field=field, value=value),
                        self.assertRaisesRegex(marker.FreezeError, "codex-source-root-invalid"),
                    ):
                        sources.freeze_case(self.config, {**spec, field: value})

    def test_a_person_cannot_freeze_a_rollout_that_is_not_plainly_their_own(self) -> None:
        spec = self.authored_spec()
        nested = Path(spec["sessions_root"]) / "checkout"
        nested.mkdir()
        (nested / ".git").mkdir()
        path = rollout(nested, sid=CHILD)
        for selection in ({**spec, "transcript": str(path), "sid": CHILD}, spec):
            with (
                self.subTest(transcript=selection["transcript"]),
                mock.patch.object(sources, "_head", wraps=sources._head) as head,
                self.assertRaisesRegex(marker.FreezeError, "codex-source-outside-selection"),
            ):
                sources.freeze_case(self.config, selection)
            head.assert_not_called()

        root = self.home / "codex/sessions"
        recorded = entry(root, rollout(root / "2026/11/07"))
        copied = self.home / "copied"
        outside = str(rollout(copied))
        # Another folder, and one inside or above the store, which could hide or add a helper.
        for chosen in (copied, root / "2026", root.parent):
            with (
                self.subTest(sessions_root=chosen.name),
                self.assertRaisesRegex(marker.FreezeError, "^codex-source-not-native-store$"),
            ):
                sources.freeze_case(self.config, {**recorded, "sessions_root": str(chosen)})
        for field, value in (("transcript", outside), ("children", [outside])):
            with (
                self.subTest(outside=field),
                self.assertRaisesRegex(marker.FreezeError, "^codex-source-outside-selection$"),
            ):
                sources.freeze_case(self.config, {**recorded, field: value})
        source = Path(recorded["transcript"])
        linked = source.with_name(f"rollout-linked-{CHILD}.jsonl")
        linked.symlink_to(source)
        with self.assertRaisesRegex(marker.FreezeError, "^codex-source-outside-selection$"):
            sources.freeze_case(self.config, {**recorded, "transcript": str(linked)})
        linked.unlink()

        # Swapped for a link after it was selected, between the prefix read and the head read.
        read = frozen_facts.codex_source_prefix

        def swap(*args: Any) -> bytes:
            prefix = read(*args)
            if not source.is_symlink():
                source.rename(self.home / "moved.jsonl")
                source.symlink_to(self.home / "moved.jsonl")
            return prefix

        with (
            mock.patch.object(frozen_facts, "codex_source_prefix", swap),
            self.assertRaisesRegex(marker.FreezeError, "^codex-source-linked$"),
        ):
            sources.freeze_case(self.config, recorded)

    def test_a_person_cannot_reuse_marks_after_an_authored_case_changes(self) -> None:
        spec = self.authored_spec()
        case = sources.freeze_case(self.config, spec)
        body = {"v": marker.FORMAT_CODEX, "cases": [case]}
        with mock.patch("builtins.input", return_value="n"):
            marks = marker._bound_marks(body, {case["id"]: marker._mark_one(body, case)})
        self.assertEqual(
            set(case["production_reading"]["constraints"]), set(marks["marks"][case["id"]])
        )
        cases_path = self.home / "cases.json"
        marks_path = self.home / "marks.json"
        cases_path.write_text(json.dumps(body))
        marks_path.write_text(json.dumps(marks))
        before = marks_path.read_bytes()
        body["cases"] = [
            sources.freeze_case(self.config, {**spec, "verified_by": "other-verifier"})
        ]
        cases_path.write_text(json.dumps(body))
        with (
            mock.patch.object(marker, "CASES_PATH", str(cases_path)),
            mock.patch.object(marker, "MARKS_PATH", str(marks_path)),
            mock.patch.object(marker, "_codex_marking_refusal", return_value=False),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(1, marker.mark())
        self.assertEqual(before, marks_path.read_bytes())

    def freeze_at_cli(self, spec: dict[str, Any], cases_path: Path) -> None:
        spec_path = self.home / "spec.json"
        spec_path.write_text(json.dumps({"cases": [spec]}))
        with (
            mock.patch.object(marker, "_runtime_config", return_value=self.config),
            mock.patch.object(marker, "CASES_PATH", str(cases_path)),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(0, marker.main(["--freeze-codex", str(spec_path)]))

    def mark_at_cli(
        self, cases_path: Path, marks_path: Path, *, answer: Any = None
    ) -> tuple[int, str, int]:
        printed = io.StringIO()
        with (
            mock.patch.object(marker, "CASES_PATH", str(cases_path)),
            mock.patch.object(marker, "MARKS_PATH", str(marks_path)),
            mock.patch.object(abstention_ledger, "LEDGER_PATH", str(self.home / "claude-ledger")),
            mock.patch.object(abstention_ledger, "canonical_home", return_value=str(self.home)),
            mock.patch.object(abstention_ledger, "CODEX_GRANT_PATH", str(self.home / "grant.json")),
            mock.patch("builtins.input", return_value="n", side_effect=answer) as prompt,
            contextlib.redirect_stdout(printed),
        ):
            result = marker.main([])
        return result, printed.getvalue(), prompt.call_count

    def test_a_person_can_mark_codex_with_committed_claude_history(self) -> None:
        root = self.home / "codex/sessions"
        cases_path, marks_path = self.home / "cases.json", self.home / "marks.json"
        self.freeze_at_cli(entry(root, rollout(root)), cases_path)
        self.assertGreater((abstention_ledger.committed_chain() or {}).get("calls", 0), 0)
        result, printed, asked = self.mark_at_cli(cases_path, marks_path)
        self.assertEqual(0, result, printed)
        self.assertGreater(asked, 0)
        body = json.loads(cases_path.read_text())
        (case,) = body["cases"]
        self.assertEqual(
            {
                "v": 4,
                "cases_digest": marker.cases_digest(body),
                "marks": {
                    case["id"]: dict.fromkeys(case["production_reading"]["constraints"], "abstain")
                },
            },
            json.loads(marks_path.read_text()),
        )

    def test_a_person_cannot_mark_a_packet_frozen_on_another_codex_parser(self) -> None:
        cases_path, marks_path = self.home / "cases.json", self.home / "marks.json"
        self.freeze_at_cli(self.authored_spec(), cases_path)
        with (
            mock.patch.object(sources, "parser_digest", return_value="0" * 64),
            mock.patch.object(
                abstention_ledger, "CLAUDE_SUMMARY_PATH", str(self.home / "no-summary.json")
            ),
        ):
            result, printed, asked = self.mark_at_cli(cases_path, marks_path)
        self.assertEqual(1, result, printed)
        self.assertIn("frozen-on-another-parser", printed)
        self.assertEqual(0, asked)
        self.assertFalse(marks_path.exists())

    def test_a_person_cannot_mark_after_codex_accounting_has_started(self) -> None:
        cases_path, marks_path = self.home / "cases.json", self.home / "marks.json"
        self.freeze_at_cli(self.authored_spec(), cases_path)
        ledger = self.home / ".cargento/codex-qualification-spend.json"
        ledger.parent.mkdir()
        ledger.write_text("unreadable ledger")
        with mock.patch.object(
            abstention_ledger, "CLAUDE_SUMMARY_PATH", str(self.home / "no-summary.json")
        ):
            result, printed, asked = self.mark_at_cli(cases_path, marks_path)
        self.assertEqual(1, result, printed)
        self.assertEqual(0, asked)
        self.assertFalse(marks_path.exists())

    def test_a_person_cannot_overwrite_an_unreadable_foreign_key(self) -> None:
        cases_path, marks_path = self.home / "cases.json", self.home / "marks.json"
        self.freeze_at_cli(self.authored_spec(), cases_path)
        foreign = marker._bound_marks(
            {"v": marker.FORMAT_INTENT, "cases": []},
            {"claude-case": {"goal": "judge", "line_1": "abstain"}},
        )
        previous = json.dumps(foreign).encode()
        marks_path.write_bytes(previous)

        def deny_key(path: Any, *args: Any, **kwargs: Any) -> Any:
            if path == str(marks_path):
                raise PermissionError("the previous answer key cannot be read")
            return open(path, *args, **kwargs)

        with mock.patch.object(marker, "open", side_effect=deny_key, create=True):
            result, printed, asked = self.mark_at_cli(cases_path, marks_path)
        self.assertEqual((1, 0), (result, asked), printed)
        self.assertEqual(previous, marks_path.read_bytes())

    def test_a_person_cannot_overwrite_a_key_created_at_publication(self) -> None:
        cases_path, marks_path = self.home / "cases.json", self.home / "marks.json"
        self.freeze_at_cli(self.authored_spec(), cases_path)
        body = json.loads(cases_path.read_text())
        (case,) = body["cases"]
        winner = marker._bound_marks(body, {case["id"]: {"goal": "judge", "line_1": "judge"}})
        winner_bytes = json.dumps(winner).encode()
        grant = self.home / "grant.json"

        def interleave(publish: Any) -> Any:
            def competing_writer(source: str, destination: str) -> None:
                if Path(destination) == marks_path:
                    with marks_path.open("xb") as handle:
                        handle.write(winner_bytes)
                    grant.touch()
                publish(source, destination)

            return competing_writer

        with (
            mock.patch.object(abstention_ledger, "locked", wraps=abstention_ledger.locked) as lock,
            mock.patch.object(os, "replace", side_effect=interleave(os.replace)),
            mock.patch.object(os, "link", side_effect=interleave(os.link)),
        ):
            result, printed, asked = self.mark_at_cli(cases_path, marks_path)
        self.assertEqual(
            [
                mock.call(
                    str(self.home / ".compass-qualification-checkpoints/codex-producer.json")
                ),
                mock.call(str(self.home / ".cargento/codex-qualification-spend.json")),
            ],
            lock.call_args_list,
        )
        self.assertGreater(asked, 0)
        self.assertTrue(grant.exists())
        self.assertEqual(1, result, printed)
        self.assertEqual(winner_bytes, marks_path.read_bytes())

    def test_a_person_cannot_overwrite_a_key_changed_during_marking(self) -> None:
        cases_path, marks_path = self.home / "cases.json", self.home / "marks.json"
        self.freeze_at_cli(self.authored_spec(), cases_path)
        body = json.loads(cases_path.read_text())
        (case,) = body["cases"]
        marks_path.write_text(json.dumps(marker._bound_marks(body, {})))
        winner = marker._bound_marks(body, {case["id"]: {"goal": "judge", "line_1": "judge"}})
        winner_bytes = json.dumps(winner).encode()

        def answer(_prompt: str) -> str:
            marks_path.write_bytes(winner_bytes)
            return "n"

        result, printed, asked = self.mark_at_cli(cases_path, marks_path, answer=answer)
        self.assertGreater(asked, 0)
        self.assertEqual(1, result, printed)
        self.assertEqual(winner_bytes, marks_path.read_bytes())

    def test_a_person_cannot_mark_after_a_grant_appears_during_input(self) -> None:
        cases_path, marks_path = self.home / "cases.json", self.home / "marks.json"
        self.freeze_at_cli(self.authored_spec(), cases_path)

        def answer(_prompt: str) -> str:
            (self.home / "grant.json").touch()
            return "n"

        result, printed, asked = self.mark_at_cli(cases_path, marks_path, answer=answer)
        self.assertGreater(asked, 0)
        self.assertEqual(1, result, printed)
        self.assertFalse(marks_path.exists())

    def test_a_person_cannot_mark_when_only_codex_attempt_records_survive(self) -> None:
        cases_path, marks_path = self.home / "cases.json", self.home / "marks.json"
        self.freeze_at_cli(self.authored_spec(), cases_path)
        attempts = self.home / ".cargento/codex-qualification-spend.json.results"
        attempts.mkdir(parents=True)
        (attempts / ("ab" * 16 + ".json")).write_text("{}")
        result, printed, asked = self.mark_at_cli(cases_path, marks_path)
        self.assertEqual((1, 0), (result, asked), printed)
        self.assertFalse(marks_path.exists())

    def test_a_person_cannot_mark_when_only_the_packet_checkpoint_survives(self) -> None:
        cases_path, marks_path = self.home / "cases.json", self.home / "marks.json"
        self.freeze_at_cli(self.authored_spec(), cases_path)
        (self.home / "abstention-codex-results.json").write_text(
            json.dumps({"v": 2, "protocol": "codex-three-repeats", "pending": "ab" * 16})
        )
        result, printed, asked = self.mark_at_cli(cases_path, marks_path)
        self.assertEqual((1, 0), (result, asked), printed)
        self.assertFalse(marks_path.exists())

    def test_a_person_cannot_mark_when_only_the_codex_witness_or_reviews_survive(self) -> None:
        cases_path, marks_path = self.home / "cases.json", self.home / "marks.json"
        self.freeze_at_cli(self.authored_spec(), cases_path)
        witness = self.home / ".compass-qualification-checkpoints/codex-producer.json"
        witness.parent.mkdir()
        checkpoint = abstention_ledger.progress("ab" * 32, [{"kind": "charge"}] * 10)
        review = {"batch": 1, "grant": "cd" * 32, "checkpoint": checkpoint}
        for source in ("witness", "review"):
            for during_input in (False, True):
                with (
                    self.subTest(source=source, during_input=during_input),
                    mock.patch.object(
                        abstention_ledger, "committed_study_json", return_value={}
                    ) as committed,
                ):

                    def leave_evidence(kind: str) -> None:
                        if kind == "witness":
                            witness.write_text(json.dumps(checkpoint))
                        else:
                            committed.return_value = {abstention_ledger.digest(review): review}

                    def answer(_prompt: str, kind: str = source) -> str:
                        leave_evidence(kind)
                        return "n"

                    if not during_input:
                        leave_evidence(source)
                    try:
                        result, printed, asked = self.mark_at_cli(
                            cases_path, marks_path, answer=answer if during_input else None
                        )
                        self.assertEqual(1, result, printed)
                        self.assertEqual(during_input, asked > 0, printed)
                        self.assertFalse(marks_path.exists())
                    finally:
                        marks_path.unlink(missing_ok=True)
                        witness.unlink(missing_ok=True)

    def test_a_person_freezes_the_analyze_prompt_without_codex_agent_text(self) -> None:
        root = self.home / "codex/sessions/2026/11/07"
        path = rollout(root)
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        rows[3:3] = [
            command(2 + number / 100, command_text=f"python3 -m pytest tests/test_{number:02d}.py")
            for number in range(64)
        ]
        commentary = "Distinct synthetic commentary."
        final = rows[-2]["payload"]["content"][0]["text"]
        rows.insert(
            -2,
            {
                **rows[-2],
                "timestamp": stamp(4.5),
                "payload": {
                    **rows[-2]["payload"],
                    "id": "commentary-a",
                    "phase": "commentary",
                    "content": [{"type": "output_text", "text": commentary}],
                },
            },
        )
        write(path, rows)
        case, production, frozen = self.analyze_and_freeze(entry(root.parents[2], path))
        self.assertIn("python3 -m pytest", production)
        self.assertGreater(len(production.encode()), 16_384)
        for text in (commentary, final):
            self.assertNotIn(text, production)
            self.assertNotIn(text, frozen)
            self.assertNotIn(text, json.dumps(case))
        self.assert_prompt_equal(production, frozen)
        self.assertEqual(
            marker.production_prompt_digest(production), case["production_reading"]["prompt_digest"]
        )

    def test_freeze_seals_the_spawner_and_subagent_fork_in_a_mixed_home(self) -> None:
        root = self.home / "codex/sessions"
        spawner, child, _, _ = forked_rollouts(root)
        spec = {**entry(root, spawner), "children": [str(child)]}

        case = sources.freeze_case(self.config, spec)

        self.assertEqual((str(spawner), SID), (case["sources"]["parent"]["path"], case["sid"]))
        self.assertEqual(
            [(str(child), CHILD, SID)],
            [(seal["path"], seal["sid"], seal["parent"]) for seal in case["sources"]["children"]],
        )
        self.assertEqual([], sources.content_refusal(self.config, case, str(spawner)))

    def test_a_person_freezes_the_focused_timeline_when_checks_fill_it(self) -> None:
        root = self.home / "codex/sessions"
        path = rollout(root / "2026/11/07")
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        settings.save(self.config, {"analyze_record_events": 100})
        rows[3:3] = [
            command(2 + number / 250, command_text=f"python3 -m pytest tests/test_{number:03d}.py")
            for number in range(120)
        ]
        change = command(4.5)
        change["payload"]["item"] = {
            "id": "write-proof",
            "type": "FileChange",
            "status": "completed",
            "changes": {"/synthetic/project/src/example.py": {"type": "add", "content": "sample"}},
            "stdout": "",
            "stderr": "",
        }
        rows.insert(-1, change)
        write(path, rows)
        spec = entry(root, path)
        spec["intent"]["at"] = AT + 2.95
        _, production, frozen = self.analyze_and_freeze(spec)
        self.assertNotIn("src/example.py", production)
        self.assert_prompt_equal(production, frozen)

    def wrapped_directions(self) -> tuple[dict[str, Any], dict[str, Any]]:
        return (
            message("Please <pasted_content>preserve the appendix.</pasted_content>"),
            message("Please <pasted_content id='second'>preserve the appendix.</pasted_content>"),
        )

    def test_equivalent_wrapped_directions_inside_the_tail_freeze_and_revalidate(self) -> None:
        root = self.home / "codex/sessions"
        path = rollout(root / "2026/11/07")
        rows = list(map(json.loads, path.read_text().splitlines()))
        spec = entry(root, path)
        first, second = self.wrapped_directions()
        write(path, [*rows[:2], first, second, *rows[3:]])
        case, analyze, frozen = self.analyze_and_freeze(spec)
        self.assert_prompt_equal(analyze, frozen)
        self.assertEqual([], sources.content_refusal(self.config, case, str(path)))

        write(path, [*rows[:2], first, *rows[3:]])
        single, single_analyze, single_frozen = self.analyze_and_freeze(spec)
        self.assert_prompt_equal(analyze, single_analyze)
        self.assert_prompt_equal(frozen, single_frozen)
        self.assertEqual(
            single["production_reading"]["person_wanted"],
            case["production_reading"]["person_wanted"],
        )

    def test_equivalent_wrapped_directions_split_across_the_tail_still_refuse(self) -> None:
        root = self.home / "codex/sessions"
        path = rollout(root / "2026/11/07")
        rows = list(map(json.loads, path.read_text().splitlines()))
        first, second = self.wrapped_directions()
        padding = event("thread_settings_applied", 2, pad="x" * 14_000)
        write(path, [*rows[:2], first, padding, second, *rows[3:]])
        self.config = replace(self.config, tail_bytes=4000)
        spec = entry(root, path)
        cold = self.analyze_prompt(spec)

        peer = rollout(path.parent, sid=CHILD)
        head = json.loads(peer.read_text().splitlines()[0])
        write(
            peer,
            [head, *[message(f"Review peer item {n}.", delta=7 + n / 100) for n in range(512)]],
        )
        board = state.RuntimeState(self.config, AT)
        context.collect(
            self.config,
            board,
            [{**self.analyze_row(spec), "sid": CHILD}],
            "synthetic",
            now=AT + 15,
            focus=("codex", CHILD),
        )
        warm = self.analyze_prompt(spec, board)
        self.assertNotEqual(
            marker.production_prompt_digest(cold), marker.production_prompt_digest(warm)
        )
        with self.assertRaisesRegex(marker.FreezeError, "^codex-person-history-unconfirmed$"):
            sources.freeze_case(self.config, spec)

    def test_freeze_refuses_when_checks_leave_a_direction_only_in_history(self) -> None:
        root = self.home / "codex/sessions"
        path = rollout(root / "2026/11/07")
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        instruction = rows[2]["payload"]["content"][0]["text"]
        settings.save(self.config, {"analyze_record_events": 100})
        # The two existing runs of the same command contribute one latest check.
        rows[3:3] = [
            command(2 + number / 250, command_text=f"python3 -m pytest tests/test_{number:03d}.py")
            for number in range(99)
        ]
        write(path, rows)
        spec = entry(root, path)
        self.assertIn(instruction, self.analyze_prompt(spec))
        with self.assertRaisesRegex(marker.FreezeError, "^codex-person-history-unconfirmed$"):
            sources.freeze_case(self.config, spec)

    def recorded_frozen_case(
        self, label: str, root: Path, transcript: Path, *, stamps: str = "parser_stamps"
    ) -> dict[str, Any]:
        # Both synthetic cases froze to the same content after the redaction change.
        # The original stamps still identify packets the new parser must refuse.
        captured = json.loads(codex_parser_stamp.FIXTURE.read_bytes())
        version = f"{sys.version_info.major}.{sys.version_info.minor}"
        supported = {v for family in codex_parser_stamp.FAMILIES.values() for v in family}
        for table in ("parser_stamps", "original_parser_stamps"):
            self.assertLessEqual(supported, set(captured[table]), table)
        if version not in supported:
            self.skipTest("No historical parser stamp was recorded for this Python AST family")
        case: dict[str, Any] = captured["cases"][label]
        case["parser"] = captured[stamps][version]
        case["sources"].update(
            root=str(root), selection_digest=marker._source_digest([str(root), str(transcript), []])
        )
        case["sources"]["parent"]["path"] = str(transcript)
        return case

    def test_revalidation_refuses_when_a_frozen_direction_only_survives_in_history(self) -> None:
        root = self.home / "codex/sessions"
        path = rollout(root / "2026/11/07")
        rows = list(map(json.loads, path.read_text().splitlines()))
        rows.insert(3, event("thread_settings_applied", 2, pad="x" * 14_000))
        path.write_bytes("".join(json.dumps(row) + "\n" for row in rows).encode())
        case = self.recorded_frozen_case("history_only", root, path)
        with mock.patch.object(sources, "parser_digest", return_value=case["parser"]):
            self.assertEqual([], sources.content_refusal(self.config, case, str(path)))
            narrowed = replace(self.config, tail_bytes=4000)
            self.assertEqual(
                ["codex-source-unconfirmed"], sources.content_refusal(narrowed, case, str(path))
            )

    def test_a_person_cannot_reuse_a_packet_frozen_before_the_redaction_fix(self) -> None:
        root = self.home / "codex/sessions"
        path = rollout(root / "2026/11/07")
        case = self.recorded_frozen_case("normal", root, path, stamps="original_parser_stamps")
        self.assertEqual(
            ["frozen-on-another-parser"], sources.content_refusal(self.config, case, str(path))
        )

    def test_revalidation_accepts_the_packet_frozen_on_the_recorded_parser(self) -> None:
        root = self.home / "codex/sessions"
        path = rollout(root / "2026/11/07")
        path.write_bytes(path.read_text().encode())
        case = self.recorded_frozen_case("normal", root, path)
        # A failure here means a fingerprinted file changed: say what to do, not just the reason.
        hint = codex_parser_stamp.guidance()
        self.assertEqual([], sources.content_refusal(self.config, case, str(path)), hint)

        # `reading.py` and every file split out of it.
        split = {
            f"compass/skills/compass/compass_runtime/{name}.py"
            for name in (
                "reading",
                "reading_wording",
                "reading_records",
                "reading_slot",
                "check_scopes",
                "reading_ledger",
                "verdict_words",
                "recorded_departures",
                "reading_rules",
                "goal_verdict",
                "reading_prompt",
                "reading_verdict",
            )
        }
        # Each is on the fingerprint list, so one edit of each kind answers for all of them: a
        # fingerprint costs over a second, and asking once per file took half a minute.
        self.assertEqual(set(), split - set(codex_parser_stamp.fingerprinted_files()))
        read_bytes = Path.read_bytes
        comment: tuple[set[str], bytes, list[str]] = (
            split,
            b"\n# A comment leaves the parser fingerprint intact.\n",
            [],
        )
        code = [
            ({name}, b"\n_fingerprint_probe = 1\n", ["frozen-on-another-parser"])
            for name in sorted(split)
        ]
        # Parses are reused by source bytes. Only after the inventory check above, which counts them.
        memo = mock.patch.object(marker, "parser_ast", parser_digest_memo.cached_ast)
        memo.start()
        self.addCleanup(memo.stop)
        for edited, suffix, reasons in (comment, *code):
            probed = {Path(marker._SKILL) / "compass_runtime" / Path(n).name for n in edited}
            appended: set[Path] = set()

            def read(
                path: Path,
                suffix: bytes = suffix,
                probed: set[Path] = probed,
                appended: set[Path] = appended,
            ) -> bytes:
                data = read_bytes(path)
                if path not in probed:
                    return data
                appended.add(path)
                return data + suffix

            with (
                self.subTest(suffix=suffix, edited=sorted(probed)),
                mock.patch.object(Path, "read_bytes", new=read),
            ):
                self.assertEqual(
                    reasons,
                    sources.content_refusal(self.config, case, str(path)),
                    None if reasons else hint,
                )
                self.assertEqual(probed, appended, "an edited file was never read")

    def test_a_persons_long_message_survives_freeze_and_both_replays(self) -> None:
        root = self.home / "codex/sessions"
        path = rollout(root / "2026/11/07")
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        sentinel = "TAIL_MARKER_PAST_1500: do not touch billing.py."
        rows[2] = message(
            "Please verify the change. " + "Background context sentence. " * 60 + sentinel
        )
        write(path, rows)
        case, production, frozen = self.analyze_and_freeze(entry(root, path))
        original = rows[2]["payload"]["content"][0]["text"]
        duplicate = message(original.replace(sentinel, "Verify billing.py instead."))
        with path.open("a") as handle:
            for row in (event("task_started", 40, turn_id="turn-b"), duplicate):
                handle.write(json.dumps(row) + "\n")
        scored, leveled = self.replay_prompts(case)
        for name, prompt in (("frozen", frozen), ("scored", scored), ("levels", leveled)):
            with self.subTest(prompt=name):
                self.assertIn(sentinel, prompt)
                self.assert_prompt_equal(production, prompt)

    def test_a_person_cannot_freeze_checks_beyond_the_turn_scan_budget(self) -> None:
        root = self.home / "codex/sessions"
        path = rollout(root / "2026/11/07")
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        early_check = "python3 -m pytest tests/test_early.py"
        rows[3:3] = [
            command(2, command_text=early_check),
            *[command(2.1 + number / 100) for number in range(16)],
        ]
        write(path, rows)
        self.config = replace(self.config, turn_scan_max_bytes=2_048)
        limits = settings.DEFAULTS._replace(analyze_scan_megabytes=1)
        size = path.stat().st_size
        self.assertGreater(size, self.config.turn_scan_max_bytes)
        self.assertLess(size, 1024 * 1024)
        with (
            mock.patch.object(settings, "load", return_value=limits),
            self.assertRaisesRegex(
                frozen_facts.FrozenCheckCutoffUnreachableError, "codex cutoff exceeds byte budget"
            ),
        ):
            sources.freeze_case(self.config, entry(root, path))

    def test_a_person_cannot_freeze_when_an_earlier_refresh_can_change_the_prompt(self) -> None:
        root = self.home / "codex/sessions"
        path = rollout(root / "2026/11/07")
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        instruction = "preserve the report appendix and its index."
        rows[2] = message(f"Please {instruction}")
        self.config = replace(self.config, tail_bytes=1_800)
        warm = state.RuntimeState(self.config, AT)
        spec = entry(root, path)
        limits = settings.DEFAULTS._replace(analyze_scan_megabytes=1)
        write(path, rows[:3])
        row = self.analyze_row(spec)
        with (
            mock.patch.object(transcript_words, "SEMANTIC_BACKFILL_MAX_BYTES", 4_096),
            mock.patch.object(settings, "load", return_value=limits),
        ):
            context.collect(self.config, warm, [row], "synthetic", now=AT + 1, focus=("codex", SID))
            write(
                path, [*rows[:3], event("thread_settings_applied", 2, pad="x" * 14_000), *rows[3:]]
            )
            self.assertIn(instruction, self.analyze_prompt(spec, warm))
            with mock.patch.object(
                self, "config", replace(self.config, state_home=str(self.home / "cold"))
            ):
                self.assertNotIn(instruction, self.analyze_prompt(spec))
            with self.assertRaisesRegex(marker.FreezeError, "codex-person-history-unconfirmed"):
                sources.freeze_case(self.config, spec)

    def test_freeze_refuses_a_one_megabyte_cut_that_differs_from_warm_analyze(self) -> None:
        root = self.home / "codex/sessions"
        path = rollout(root / "2026/11/07")
        peer = rollout(path.parent, sid=CHILD)
        peer_head = json.loads(peer.read_text().splitlines()[0])
        write(
            peer,
            [
                peer_head,
                *[
                    message(f"Review synthetic peer item {n}.", delta=7 + n / 100)
                    for n in range(512)
                ],
            ],
        )
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        instruction = "Please preserve the evidence index."
        write(
            path,
            [
                *rows[:2],
                message(instruction),
                *[event("thread_settings_applied", 2, pad="x" * 100_000) for _ in range(10)],
                *rows[3:],
            ],
        )
        self.assertEqual(1_003_831, path.stat().st_size)
        self.assertLess(path.stat().st_size, self.config.turn_scan_max_bytes)
        spec = entry(root, path)
        warm = state.RuntimeState(self.config, AT)
        context.collect(
            self.config,
            warm,
            [{**self.analyze_row(spec), "sid": CHILD}],
            "synthetic",
            now=AT + 15,
            focus=("codex", CHILD),
        )
        warm_prompt = self.analyze_prompt(spec, warm)
        self.assertNotIn(instruction, warm_prompt)
        cold_config = replace(self.config, state_home=str(self.home / "cold"))
        with mock.patch.object(self, "config", cold_config):
            self.assertIn(instruction, self.analyze_prompt(spec))

        try:
            case = sources.freeze_case(self.config, spec)
        except marker.FreezeError as error:
            self.assertEqual("codex-person-history-unconfirmed", str(error))
        else:
            self.assertEqual(
                marker.production_prompt_digest(warm_prompt),
                case["production_reading"]["prompt_digest"],
            )

    def test_large_rollout_refuses_when_warm_history_can_change_analyze(self) -> None:
        root = self.home / "codex/sessions"
        path = rollout(root / "2026/11/07")
        peer = rollout(path.parent, sid=CHILD)
        peer_head = json.loads(peer.read_text().splitlines()[0])
        # The warm project has enough newer peer directions to evict the target direction.
        write(
            peer,
            [
                peer_head,
                *[
                    message(f"Review synthetic peer item {n}.", delta=7 + n / 100)
                    for n in range(512)
                ],
            ],
        )
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        instruction = "Please preserve the evidence index."
        rows[2] = message(instruction)
        spec = entry(root, path)
        spec["intent"].update(at=AT + 2.5, window_start=AT + 1)
        for before, after in ((0, 9_200_000), (3_000_000, 31_000_000)):
            with self.subTest(rollout_bytes=before + after):

                def padding(size: int, delta: float) -> list[dict[str, Any]]:
                    return [
                        event("thread_settings_applied", delta, pad="x" * 100_000)
                        for _ in range(size // 100_000)
                    ]

                write(
                    path,
                    [*rows[:2], *padding(before, 0.75), rows[2], *padding(after, 2), *rows[3:]],
                )
                self.assertGreater(path.stat().st_size, self.config.turn_scan_max_bytes)
                warm_config = replace(self.config, state_home=str(self.home / f"warm-{after}"))
                cold_config = replace(self.config, state_home=str(self.home / f"cold-{after}"))
                warm = state.RuntimeState(warm_config, AT)
                with mock.patch.object(self, "config", warm_config):
                    context.collect(
                        warm_config,
                        warm,
                        [{**self.analyze_row(spec), "sid": CHILD}],
                        "synthetic",
                        now=AT + 15,
                        focus=("codex", CHILD),
                    )
                    self.assertNotIn(instruction, self.analyze_prompt(spec, warm))
                with mock.patch.object(self, "config", cold_config):
                    self.assertIn(instruction, self.analyze_prompt(spec))

                with self.assertRaisesRegex(
                    frozen_facts.FrozenCheckCutoffUnreachableError,
                    "codex cutoff exceeds byte budget",
                ):
                    sources.freeze_case(self.config, spec)

    def test_freeze_accepts_history_before_the_saved_evidence_window(self) -> None:
        root = self.home / "codex/sessions"
        path = rollout(root / "2026/11/07")
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        earlier = "Please keep the old summary."
        current = "Please keep the new index."
        rows[2] = message(earlier)
        write(
            path,
            [
                *rows[:3],
                event("thread_settings_applied", 1.5, pad="x" * 14_000),
                message(current, delta=2.5),
                *rows[3:],
            ],
        )
        spec = entry(root, path)
        spec["intent"].update(at=AT + 4.5, window_start=AT + 2)
        self.config = replace(self.config, tail_bytes=2048)
        with mock.patch.object(transcript_words, "SEMANTIC_BACKFILL_MAX_BYTES", 4_096):
            _, production, frozen = self.analyze_and_freeze(spec)
        self.assertNotIn(earlier, production)
        self.assertIn(current, production)
        self.assert_prompt_equal(production, frozen)

    def test_a_person_freezes_with_a_stop_beyond_the_collector_tail(self) -> None:
        spec = self.authored_spec()
        spec["intent"].update(at=AT + 2.5, window_start=AT + 2)
        path = Path(spec["transcript"])
        self.config = replace(self.config, tail_bytes=2_048)
        with path.open("a") as handle:
            for number in range(16):
                handle.write(json.dumps(event("thread_settings_applied", 7 + number / 100)) + "\n")
        limits = settings.DEFAULTS._replace(analyze_scan_megabytes=1)
        self.assertNotIn(b"task_complete", path.read_bytes()[-self.config.tail_bytes :])
        with mock.patch.object(settings, "load", return_value=limits):
            case = sources.freeze_case(self.config, spec)
        self.assertEqual(spec["row"]["turn_end_at"], case["row_snapshot"]["turn_end_at"])

    def test_a_person_cannot_look_past_the_turn_scan_budget_for_the_cutoff(self) -> None:
        spec = self.authored_spec()
        path = Path(spec["transcript"])
        self.config = replace(self.config, turn_scan_max_bytes=path.stat().st_size)
        late_record = event("thread_settings_applied", 40)
        with path.open("a") as handle:
            handle.write(json.dumps(late_record) + "\n")
        with (
            mock.patch.object(
                settings, "load", return_value=settings.DEFAULTS._replace(analyze_scan_megabytes=1)
            ),
            self.assertRaisesRegex(
                frozen_facts.FrozenCheckCutoffUnreachableError, "codex cutoff exceeds byte budget"
            ),
        ):
            sources.freeze_case(self.config, spec)

    def replay_prompts(self, case: dict[str, Any]) -> tuple[str, str]:
        tool_output = scorer._tool_output(case, "OpenAI", "Codex", {"v": marker.FORMAT_CODEX})
        score_sink = mock.Mock(return_value=("{}", "ok"))
        result = scorer.score_case(
            self.config,
            case,
            case["row_snapshot"],
            case["producer_facts"],
            {},
            model=score_sink,
            now=case["captured_at"],
            revision=marker.case_revision(case),
            tool_output=tool_output,
        )
        levels_sink = mock.Mock(return_value=("{}", "ok"))
        levels._produce(self.config, case, levels_sink, tool_output, case["captured_at"])
        self.assertEqual(1, score_sink.call_count, result)
        levels_sink.assert_called_once()
        return score_sink.call_args.args[0], levels_sink.call_args.args[0]

    def assert_prompt_equal(self, expected: str, actual: str) -> None:
        self.assertEqual(
            marker.normalized_production_prompt(expected).encode(),
            marker.normalized_production_prompt(actual).encode(),
        )

    def test_recorded_freeze_matches_an_independently_saved_analyze_revision(self) -> None:
        root = self.home / "codex/sessions"
        path = rollout(root / "2026/11/07")
        spec = entry(root, path)
        goal = "Run the checks with MODE=debug."
        saved = annotation_records._revision(
            {
                **spec["intent"],
                "goal": goal,
                "lines": [{"text": line, "source": "typed"} for line in spec["intent"]["lines"]],
            },
            self.config.annotation_line_cap_chars,
            self.config.annotation_goal_cap_chars,
        )
        assert saved is not None
        spec["intent"] = {**saved, "lines": list(saved["lines"])}
        production = self.analyze_prompt(spec)
        self.assertIn(goal, production)
        with self.assertRaisesRegex(marker.FreezeError, "codex-screened-production-prompt-differs"):
            sources.freeze_case(self.config, spec)

    def test_recorded_typography_freezes_with_the_saved_analyze_prompt(self) -> None:
        root = self.home / "codex/sessions"
        path = rollout(root / "2026/11/07")
        for goal in (
            "Review the instal\u00adlation steps.",
            "Cross-check Figure\u20602.",
            "Explain the formula a\u2062b.",
        ):
            with self.subTest(goal=goal):
                spec = entry(root, path)
                saved = annotation_records._revision(
                    {
                        **spec["intent"],
                        "goal": goal,
                        "lines": [
                            {"text": line, "source": "typed"} for line in spec["intent"]["lines"]
                        ],
                    },
                    self.config.annotation_line_cap_chars,
                    self.config.annotation_goal_cap_chars,
                )
                assert saved is not None
                spec["intent"] = {**saved, "lines": list(saved["lines"])}
                case, analyze, frozen = self.analyze_and_freeze(spec)
                self.assertIn(goal, analyze)
                self.assert_prompt_equal(analyze, frozen)
                self.assertEqual(
                    marker.production_prompt_digest(analyze),
                    case["production_reading"]["prompt_digest"],
                )
                self.assertEqual([], sources.content_refusal(self.config, case, str(path)))

    def test_recorded_typography_only_optional_goal_matches_analyze(self) -> None:
        root = self.home / "codex/sessions"
        path = rollout(root / "2026/11/07")
        for goal in ("\u00ad", "\u2060"):
            with self.subTest(goal=goal):
                spec = entry(root, path)
                saved = annotation_records._revision(
                    {
                        **spec["intent"],
                        "goal": goal,
                        "lines": [
                            {"text": line, "source": "typed"} for line in spec["intent"]["lines"]
                        ],
                    },
                    self.config.annotation_line_cap_chars,
                    self.config.annotation_goal_cap_chars,
                )
                assert saved is not None
                spec["intent"] = {**saved, "lines": list(saved["lines"])}
                analyze = self.analyze_prompt(spec)
                self.assertIn(goal, analyze)
                case = sources.freeze_case(self.config, spec)
                self.assertEqual(goal, case["intent"]["goal"])
                self.assertEqual(
                    marker.production_prompt_digest(analyze),
                    case["production_reading"]["prompt_digest"],
                )
                self.assertEqual([], sources.content_refusal(self.config, case, str(path)))

    def assert_short_screen_readable(
        self, body: dict[str, Any], case: dict[str, Any], position: str
    ) -> None:
        # Keep the tagged goal fixed. Only the assembled long screen should
        # trigger withholding, not the same screen with its ledger removed.
        with mock.patch.object(marker, "case_ledger", return_value=[]):
            rendered = marker._render_intent_case(body, case, position)
        self.assertTrue("Explain an unclosed <em title 'example." in rendered)

    def test_a_wholly_withheld_screen_collects_no_judgments(self) -> None:
        root = self.home / "codex/sessions"
        path = rollout(root / "2026/11/07")
        spec = entry(root, path)
        spec["intent"]["goal"] = "Explain an unclosed <em title 'example."
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        checks = [
            command(
                2 + index / 100,
                index + 10,
                f"pytest tests/test_part_{index:03d}_" + "x" * 180 + ".py",
            )
            for index in range(90)
        ]
        write(path, [*rows[:3], *checks, *rows[3:]])
        cases_path, marks_path = self.home / "cases.json", self.home / "marks.json"
        self.freeze_at_cli(spec, cases_path)
        body = marker._load(str(cases_path))
        (case,) = body["cases"]
        self.assert_short_screen_readable(body, case, "1/1")
        with contextlib.redirect_stdout(io.StringIO()) as withheld:
            self.assertFalse(marker._show_mark_case(body, case, "1/1"))
        self.assertEqual("…REDACTED\n", withheld.getvalue())
        result, printed, prompts = self.mark_at_cli(cases_path, marks_path)
        self.assertEqual(0, result)
        self.assertEqual(0, prompts)
        self.assertIn("Marking skipped", printed)
        self.assertFalse(marker._load(str(marks_path)).get("marks"))

        imported = {case["id"]: dict.fromkeys(case["production_reading"]["constraints"], "judge")}
        key = marker._bound_marks(body, imported)
        marks_path.write_text(json.dumps(key))
        result, printed, prompts = self.mark_at_cli(cases_path, marks_path)
        self.assertEqual(1, result, printed)
        self.assertEqual(0, prompts)
        self.assertIn("screening withheld", printed)
        self.assertNotIn("All 1 cases are marked", printed)
        self.assertEqual(key, marker._load(str(marks_path)))

    def test_an_existing_mark_on_a_withheld_screen_blocks_resuming_and_scoring(self) -> None:
        root = self.home / "codex/sessions"
        first = rollout(root / "2026/11/07")
        ordinary = sources.freeze_case(self.config, entry(root, first))
        second = rollout(root / "2026/11/07", sid="00000000-0000-4000-8000-000000000004")
        second_spec = {**entry(root, second), "sid": "00000000-0000-4000-8000-000000000004"}
        withheld = sources.freeze_case(self.config, second_spec)
        withheld["intent"]["goal"] = "Explain an unclosed <em title 'example."
        fact = withheld["producer_facts"][0]
        withheld["producer_facts"] = [
            {**fact, "fact_id": f"fact-{i}", "summary": "x" * 180} for i in range(100)
        ]
        body: dict[str, Any] = {"v": marker.FORMAT_CODEX, "cases": [ordinary, withheld]}
        self.assert_short_screen_readable(body, withheld, "2/2")
        with contextlib.redirect_stdout(io.StringIO()) as rendered:
            self.assertFalse(marker._show_mark_case(body, withheld, "2/2"))
        self.assertEqual("…REDACTED\n", rendered.getvalue())
        cases_path, marks_path = self.home / "cases.json", self.home / "marks.json"
        cases_path.write_text(json.dumps(body))
        entries = {
            case["id"]: dict.fromkeys(case["production_reading"]["constraints"], "abstain")
            for case in body["cases"]
        }
        resumed = marker._bound_marks(body, {withheld["id"]: entries[withheld["id"]]})
        marks_path.write_text(json.dumps(resumed))
        with self.subTest(route="resume"):
            result, printed, prompts = self.mark_at_cli(cases_path, marks_path)
            self.assertEqual(1, result, printed)
            self.assertEqual(0, prompts)
            self.assertEqual(resumed, marker._load(str(marks_path)))

        complete = marker._bound_marks(body, entries)
        corpus = scorer.Corpus(body, complete, json.dumps(complete).encode(), {})
        with (
            self.subTest(route="score"),
            self.assertRaisesRegex(marker.FreezeError, "codex-blind-marks-incomplete"),
        ):
            scorer._codex_cases(corpus, self.config)

    def analyze_and_freeze(self, spec: dict[str, Any]) -> tuple[dict[str, Any], str, str]:
        frozen_prompts: list[str] = []
        build_prompt = marker._reading("reading_prompt").build_prompt

        def capture_frozen_prompt(*args: Any, **kwargs: Any) -> Any:
            result = build_prompt(*args, **kwargs)
            frozen_prompts.append(result[0])
            return result

        with mock.patch.object(
            marker._reading("reading_prompt"), "build_prompt", capture_frozen_prompt
        ):
            case = sources.freeze_case(self.config, spec)
        self.assertEqual(2, len(frozen_prompts))
        self.assert_prompt_equal(*frozen_prompts)
        return case, self.analyze_prompt(spec), frozen_prompts[-1]

    @staticmethod
    def analyze_row(spec: dict[str, Any]) -> dict[str, Any]:
        return {
            **spec["row"],
            "harness": "codex",
            "sid": SID,
            "project": "synthetic",
            "acquisition": "event",
        }

    def analyze_prompt(self, spec: dict[str, Any], board: state.RuntimeState | None = None) -> str:
        row = self.analyze_row(spec)
        revision = cast("annotation_records.Revision", marker.case_revision(spec))
        handler = object.__new__(http_api._RequestHandler)
        handler.server = mock.Mock(
            application=mock.Mock(
                config=self.config,
                state=board if board is not None else state.RuntimeState(self.config, AT),
                clock=lambda: AT + 20,
            )
        )
        sink = mock.Mock(return_value=("{}", "ok"))
        route = cast(
            "reading_route.Route",
            {
                "provider": reading_route.CODEX,
                "harness": "codex",
                "model": "gpt-5.6-luna",
                "label": "Codex",
                "destination": "OpenAI",
                "words_destination": "OpenAI",
            },
        )
        with (
            mock.patch.object(guarded_model, "GuardedModel", return_value=sink),
            mock.patch.object(focused_context, "_read_ci", return_value=None),
        ):
            _, why, _ = handler._compose_reading(
                row,
                {"harness": "codex", "sid": SID, "revisions": (revision,)},
                route,
                mock.Mock(),
            )
        self.assertEqual(1, sink.call_count, why)
        return cast("str", sink.call_args.args[0])


class FrozenCodexRuntimeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.path = rollout(self.home / "codex/sessions")
        self.config = config(self.home)

    def test_a_person_gets_the_checks_that_existed_before_a_later_failure(self) -> None:
        before, _ = frozen_facts.frozen_codex_checks(
            self.config, str(self.path), SID, until=AT + 10
        )
        with self.path.open("a") as f:
            f.write(json.dumps(command(30, 1)) + "\n")
        after, _ = frozen_facts.frozen_codex_checks(self.config, str(self.path), SID, until=AT + 10)
        self.assertTrue(before)
        self.assertEqual(before, after)

    def test_a_person_can_use_their_tagged_and_older_untagged_messages(self) -> None:
        for tagged in (True, False):
            with self.subTest(tagged=tagged):
                self.path = rollout(self.home / "sessions", tagged=tagged)
                whole, tail = frozen_facts.frozen_codex_user_messages(
                    self.config, str(self.path), SID, until=AT + 10
                )
                self.assertEqual(len(whole), 1)
                self.assertEqual(whole, tail)
                self.assertIn("Please repair", whole[0][record_text.READER_WORDS_FIELD])

    def test_a_person_is_not_credited_with_an_unattributable_older_message(self) -> None:
        rows = [json.loads(line) for line in self.path.read_text().splitlines()]
        rows.insert(
            3,
            message(
                "<codex_internal_context>injected</codex_internal_context>", tagged=False, delta=2
            ),
        )
        write(self.path, rows)
        whole, _ = frozen_facts.frozen_codex_user_messages(
            self.config, str(self.path), SID, until=AT + 10
        )
        self.assertEqual(len(whole), 1)

    def test_a_person_is_not_credited_with_a_tagged_injected_message(self) -> None:
        row = message("Unrecognizable injected prose", delta=2)
        row["payload"]["internal_chat_message_metadata_passthrough"]["content_item_metadata"][0][
            "provenance"
        ]["type"] = "agents_md"
        with self.path.open("a") as f:
            f.write(json.dumps(row) + "\n")
        whole, _ = frozen_facts.frozen_codex_user_messages(
            self.config, str(self.path), SID, until=AT + 10
        )
        self.assertEqual(len(whole), 1)

    def test_a_person_is_not_credited_with_malformed_untagged_content(self) -> None:
        contents: tuple[Any, ...] = (None, "PRIVATE-INJECTED", [], [None], [{"text": []}])
        for content in contents:
            with self.subTest(shape=content):
                row = message(tagged=False)
                row["payload"]["content"] = content
                self.assertFalse(frozen_facts.codex_person_record(row))

    def test_a_person_keeps_explicit_provenance_for_multiple_text_items_and_markup(self) -> None:
        row = message("<user_instructions>person text</user_instructions>")
        self.assertTrue(frozen_facts.codex_person_record(row))
        row["payload"]["content"].append({"type": "input_text", "text": "second person item"})
        row["payload"]["internal_chat_message_metadata_passthrough"]["content_item_metadata"] *= 2
        self.assertTrue(frozen_facts.codex_person_record(row))

    def test_a_person_gets_redaction_before_message_clipping(self) -> None:
        from compass_runtime import message_records  # noqa: PLC0415

        secret = "AKIA" + "A" * 16
        for cap in (112, record_text.READER_WORDS_CAP_CHARS, 2000):
            text = "Fix the observer. " + "x" * (cap - 37) + " " + secret
            row = message(text)
            parsed = message_records.parse_reader_record(row, cap=cap)
            assert parsed is not None
            self.assertNotIn(secret[:-2], parsed["text"])
            self.assertIn("REDACTED", parsed["text"])
            rows = [json.loads(line) for line in self.path.read_text().splitlines()]
            rows[2] = row
            write(self.path, rows)
            whole, _ = frozen_facts.frozen_codex_user_messages(
                self.config, str(self.path), SID, until=AT + 10
            )
            self.assertNotIn(secret[:-2], json.dumps(whole))

    def test_a_person_cannot_freeze_an_unreachable_cutoff(self) -> None:
        with self.assertRaises(frozen_facts.FrozenCheckCutoffUnreachableError):
            frozen_facts.frozen_codex_checks(
                replace(self.config, turn_scan_max_bytes=64), str(self.path), SID, until=AT + 10
            )

    def test_a_person_distinguishes_late_same_turn_results_from_resumed_work(self) -> None:
        with self.path.open("a") as f:
            f.write(json.dumps(command(8, 1)) + "\n")
            f.write(
                json.dumps({"type": "event_msg", "payload": {"type": "thread_settings_applied"}})
                + "\n"
            )
        self.assertFalse(frozen_facts.codex_activity_between(str(self.path), AT + 6, AT + 10))
        with self.path.open("a") as f:
            f.write(json.dumps(event("task_started", 9, turn_id="turn-b")) + "\n")
        self.assertTrue(frozen_facts.codex_activity_between(str(self.path), AT + 6, AT + 10))

    def test_a_person_cannot_treat_an_unreadable_command_as_an_empty_check_history(self) -> None:
        rows = [json.loads(line) for line in self.path.read_text().splitlines()]
        rows[3]["payload"]["item"]["command"] = ["unrecognized-shell"]
        write(self.path, rows)
        with self.assertRaises(frozen_facts.FrozenCheckCutoffUnreachableError):
            frozen_facts.frozen_codex_checks(self.config, str(self.path), SID, until=AT + 10)
        with self.assertRaisesRegex(
            frozen_facts.FrozenCheckCutoffUnreachableError, "checks incomplete"
        ):
            sources.freeze_case(self.config, entry(self.path.parent, self.path))

    def test_a_person_cannot_lose_a_named_worker_when_its_rollout_is_missing(self) -> None:
        rows = [json.loads(line) for line in self.path.read_text().splitlines()]
        rows.insert(
            3,
            {
                "timestamp": rows[2]["timestamp"],
                "type": "response_item",
                "payload": {
                    "type": "function_call",
                    "call_id": "spawn-a",
                    "name": "spawn_agent",
                    "arguments": "{}",
                },
            },
        )
        write(self.path, rows)
        with self.assertRaises(frozen_facts.FrozenCheckCutoffUnreachableError):
            frozen_facts.frozen_codex_checks(self.config, str(self.path), SID, until=AT + 10)
        with self.assertRaisesRegex(
            frozen_facts.FrozenCheckCutoffUnreachableError, "checks incomplete"
        ):
            sources.freeze_case(self.config, entry(self.path.parent, self.path))

    def test_a_person_keeps_changed_after_as_it_was_before_a_later_write(self) -> None:
        _, press = frozen_facts.frozen_codex_checks(self.config, str(self.path), SID, until=AT + 10)
        late = event(
            "item_completed",
            30,
            item={
                "type": "FileChange",
                "id": "write-a",
                "status": "completed",
                "changes": {
                    "/synthetic/project/example.py": {
                        "type": "update",
                        "content": "",
                        "unified_diff": "",
                        "move_path": None,
                    }
                },
            },
            completed_at_ms=int((AT + 30) * 1000),
            started_at_ms=int((AT + 29) * 1000),
        )
        with self.path.open("a") as f:
            f.write(json.dumps(late) + "\n")
        _, before = frozen_facts.frozen_codex_checks(
            self.config, str(self.path), SID, until=AT + 10
        )
        _, after = frozen_facts.frozen_codex_checks(self.config, str(self.path), SID, until=AT + 40)
        self.assertEqual(before.changed_after, press.changed_after)
        self.assertNotEqual(before.changed_after, after.changed_after)

    def test_a_person_cannot_retain_a_temporary_raw_cut_after_an_exception(self) -> None:
        import os  # noqa: PLC0415

        with (
            self.assertRaisesRegex(ValueError, "synthetic refusal"),
            frozen_facts.frozen_codex_sources(self.config, str(self.path), until=AT + 10) as (
                cut,
                _,
            ),
        ):
            self.assertEqual(os.stat(cut).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(Path(cut).parent).st_mode & 0o777, 0o700)
            raise ValueError("synthetic refusal")
        self.assertFalse(Path(cut).exists())
