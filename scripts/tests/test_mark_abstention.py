"""What the marking tool must not do to somebody's evening.

Every test here is a defect that shipped. Two versions of this tool reached the
repository owner and both wasted his time, so these are written against the
measured failures rather than against the happy path.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from tests import parser_digest_memo
else:
    import parser_digest_memo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import abstention_ledger
import analyze_campaign
import mark_abstention

_LEDGER_PATCH: Any = None


def _never(stem: str) -> tuple[str, ...]:
    """Every continuation generation, at a throwaway path no test writes."""
    folder = tempfile.mkdtemp()
    return tuple(str(Path(folder, f"{stem}-{k}.json")) for k in range(abstention_ledger.MAX_GRANTS))


def setUpModule() -> None:
    """Never the real spend ledger: the marker refuses to write once it holds a call.

    Parser digests are computed once per source state: these tests gate on a stamp.
    """
    parser_digest_memo.install()
    global _LEDGER_PATCH  # noqa: PLW0603
    _LEDGER_PATCH = mock.patch.multiple(
        abstention_ledger,
        LEDGER_PATH=str(Path(tempfile.mkdtemp(), "never-real.json")),
        CLAUDE_SUMMARY_PATH=str(Path(tempfile.mkdtemp(), "never-committed.json")),
        CONTINUATION_PATHS=_never("never-continuation"),
        CONTINUATION_SUMMARY_PATHS=_never("never-continuation-result"),
    )
    _LEDGER_PATCH.start()


def tearDownModule() -> None:
    _LEDGER_PATCH.stop()
    parser_digest_memo.uninstall()


def _collect(sink: list[str]) -> Callable[..., None]:
    """A stand-in for print that keeps what was said."""

    def record(*args: Any, **_kwargs: Any) -> None:
        sink.append(" ".join(map(str, args)))

    return record


class GoogleSendApprovalTest(unittest.TestCase):
    @staticmethod
    def _review(purpose: str) -> dict[str, Any]:
        return {
            "purpose": purpose,
            "recipients": ["reviewer"],
            "model": "gemini-4-hydrogen-high",
            "effort": "high",
            "call_ceiling": 1,
        }

    def test_a_reviewer_learns_which_batch_is_unsupported_and_which_are_allowed(self) -> None:
        receipt = Path(self.enterContext(tempfile.TemporaryDirectory())) / "approval.json"
        inventory = mark_abstention.prepare_google_send(
            [b"screen"], **self._review("review-batch-1")
        )
        for purpose in ("review-batch-4", "review-batch-10"):
            options = self._review(purpose)
            message = f"purpose {purpose} is unsupported. Only review batches 1 to 3"
            with self.subTest(purpose=purpose):
                with self.assertRaisesRegex(abstention_ledger.LedgerError, message):
                    mark_abstention.prepare_google_send([b"screen"], **options)
                with self.assertRaisesRegex(abstention_ledger.LedgerError, message):
                    mark_abstention.approve_google_send(receipt, dict(inventory, purpose=purpose))
                with self.assertRaisesRegex(abstention_ledger.LedgerError, message):
                    mark_abstention.consume_google_send(receipt, [b"screen"], **options)
                self.assertFalse(receipt.exists())

    def test_a_reviewer_does_not_see_private_text_from_a_malformed_purpose(self) -> None:
        for purpose in (
            "review-batch-4 private",
            "review-batch-4private",
            "review-batch-private",
            "private",
            ["review-batch-4"],
        ):
            options = {**self._review("review-batch-1"), "purpose": purpose}
            with self.subTest(purpose=purpose):
                with self.assertRaises(abstention_ledger.LedgerError) as error:
                    mark_abstention.prepare_google_send([b"screen"], **options)
                self.assertIn("purpose is missing or invalid", str(error.exception))
                self.assertNotIn("private", str(error.exception))
                self.assertNotIn("unsupported", str(error.exception))

    def test_a_reviewer_knows_to_prepare_the_inventory_again_with_nonempty_screens(self) -> None:
        cases: tuple[list[Any], ...] = ([], [b"private", b""], ["private"])
        for screens in cases:
            with self.subTest(count=len(screens)):
                with self.assertRaisesRegex(
                    abstention_ledger.LedgerError,
                    "inventory is incomplete.*screens.*prepare_google_send.*Review.*before approval",
                ) as raised:
                    mark_abstention.prepare_google_send(screens, **self._review("review-batch-1"))
                self.assertNotIn("private", str(raised.exception))

    def test_a_reviewer_with_valid_screens_learns_which_other_field_to_fix(self) -> None:
        for field, value in (
            ("recipients", []),
            ("recipients", [" "]),
            ("recipients", [42]),
            ("call_ceiling", 0),
            ("call_ceiling", True),
        ):
            options = self._review("review-batch-1")
            options[field] = value
            with self.assertRaisesRegex(
                abstention_ledger.LedgerError,
                f"{field}.*prepare_google_send.*review.*before approval",
            ):
                mark_abstention.prepare_google_send([b"screen"], **options)

    def test_i_check_the_destination_and_publication_when_the_write_fails(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        options = self._review("review-batch-1")
        inventory = mark_abstention.prepare_google_send([b"screen"], **options)
        advice = (
            "cannot be written.*Check the destination.*whether the send was published"
            ".*Do not replay the send"
        )
        with self.assertRaisesRegex(abstention_ledger.LedgerError, advice):
            mark_abstention.approve_google_send(folder / "missing" / "send.json", inventory)
        receipt = folder / "send.json"
        for consumed in (False, True):
            destination = receipt
            if consumed:
                mark_abstention.approve_google_send(receipt, inventory)
                destination = folder / "send.json.consumed"
            for error in (
                FileExistsError(),
                PermissionError(13, "denied", "stage", None, str(destination)),
            ):
                with (
                    self.subTest(consumed=consumed, error=type(error).__name__),
                    mock.patch.object(abstention_ledger, "write_receipt", side_effect=error),
                    self.assertRaisesRegex(abstention_ledger.LedgerError, advice),
                ):
                    if consumed:
                        mark_abstention.consume_google_send(receipt, [b"screen"], **options)
                    else:
                        mark_abstention.approve_google_send(receipt, inventory)

    def test_i_can_correct_the_screen_encoding_before_redaction(self) -> None:
        advice = "must be UTF-8 text.*Save.*UTF-8.*redact_google_screen"
        with self.assertRaisesRegex(abstention_ledger.LedgerError, advice):
            mark_abstention.redact_google_screen(b"\xff")
        with self.assertRaisesRegex(abstention_ledger.LedgerError, advice):
            mark_abstention.prepare_google_send([b"\xff"], **self._review("review-batch-1"))

    def test_i_know_how_to_redact_before_preparing_the_inventory(self) -> None:
        options = self._review("review-batch-1")
        receipt = Path(self.enterContext(tempfile.TemporaryDirectory())) / "approval.json"
        screens = [b"Authorization: Bearer synthetic"]
        advice = "redact the Google screens.*redact_google_screen.*prepare_google_send"
        with self.assertRaisesRegex(abstention_ledger.LedgerError, advice):
            mark_abstention.prepare_google_send(screens, **options)
        with self.assertRaisesRegex(abstention_ledger.LedgerError, advice):
            mark_abstention.consume_google_send(receipt, screens, **options)

    def test_i_know_what_to_check_when_screening_withholds_a_screen(self) -> None:
        options = self._review("blind-marking")
        with (
            mock.patch.object(analyze_campaign, "QUALIFIED_MARKERS", {options["model"]}),
            self.assertRaisesRegex(
                abstention_ledger.LedgerError,
                "withheld a blind-marking screen.*Check.*after redaction",
            ),
        ):
            mark_abstention.prepare_google_send(["…REDACTED".encode()], **options)

    def test_i_compare_changes_with_the_approved_inventory_without_replay(self) -> None:
        options = self._review("review-batch-1")
        receipt = Path(self.enterContext(tempfile.TemporaryDirectory())) / "approval.json"
        inventory = mark_abstention.prepare_google_send([b"screen"], **options)
        mark_abstention.approve_google_send(receipt, inventory)
        advice = "differ from approval.*Compare.*approved inventory.*Do not replay a consumed send"
        for screen, ceiling in ((b"changed", 1), (b"screen", 2)):
            options["call_ceiling"] = ceiling
            with (
                self.subTest(ceiling=ceiling),
                self.assertRaisesRegex(abstention_ledger.LedgerError, advice),
            ):
                mark_abstention.consume_google_send(receipt, [screen], **options)
        self.assertFalse((receipt.parent / "approval.json.consumed").exists())

    def test_i_keep_the_records_and_do_not_replay_after_either_duplicate(self) -> None:
        receipt = Path(self.enterContext(tempfile.TemporaryDirectory())) / "approval.json"
        options = self._review("review-batch-1")
        inventory = mark_abstention.prepare_google_send([b"screen"], **options)
        advice = "already exists.*Keep the records.*do not replay"
        mark_abstention.approve_google_send(receipt, inventory)
        with self.assertRaisesRegex(abstention_ledger.LedgerError, advice):
            mark_abstention.approve_google_send(receipt, inventory)
        mark_abstention.consume_google_send(receipt, [b"screen"], **options)
        with self.assertRaisesRegex(abstention_ledger.LedgerError, advice):
            mark_abstention.consume_google_send(receipt, [b"screen"], **options)

    def test_a_reviewer_can_prepare_the_third_batch(self) -> None:
        inventory = mark_abstention.prepare_google_send(
            [b"screen"], **self._review("review-batch-3")
        )
        self.assertEqual("review-batch-3", inventory["purpose"])
        self.assertEqual([hashlib.sha256(b"screen").hexdigest()], inventory["payload_digests"])

    def test_a_failed_file_sync_leaves_the_approval_unpublished(self) -> None:
        receipt = Path(self.enterContext(tempfile.TemporaryDirectory())) / "approval.json"
        inventory = mark_abstention.prepare_google_send(
            [b"screen"], **self._review("review-batch-1")
        )
        with (
            mock.patch.object(os, "fsync", side_effect=OSError),
            self.assertRaisesRegex(abstention_ledger.LedgerError, "cannot be written"),
        ):
            mark_abstention.approve_google_send(receipt, inventory)
        self.assertFalse(receipt.exists())

    @unittest.skipIf(sys.platform == "win32", "Windows skips directory sync")
    def test_directory_fsync_fails_after_the_approval_is_published(self) -> None:
        receipt = Path(self.enterContext(tempfile.TemporaryDirectory())) / "approval.json"
        inventory = mark_abstention.prepare_google_send(
            [b"screen"], **self._review("review-batch-1")
        )
        fsync = os.fsync

        def fail_directory_sync(fd: int) -> None:
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                self.assertTrue(receipt.exists())
                raise OSError
            fsync(fd)

        with (
            mock.patch.object(os, "fsync", fail_directory_sync),
            self.assertRaisesRegex(abstention_ledger.LedgerError, "approval stands"),
        ):
            mark_abstention.approve_google_send(receipt, inventory)

    def test_an_owner_knows_the_approval_stands_if_directory_sync_fails(self) -> None:
        receipt = Path(self.enterContext(tempfile.TemporaryDirectory())) / "approval.json"
        options = self._review("review-batch-1")
        inventory = mark_abstention.prepare_google_send([b"screen"], **options)
        with (
            mock.patch.object(abstention_ledger, "_codex_sync_dir", side_effect=OSError),
            self.assertRaises(abstention_ledger.LedgerError) as warning,
        ):
            mark_abstention.approve_google_send(receipt, inventory)
        self.assertEqual(
            "The Google send approval stands. The receipt directory failed to sync, "
            "so the receipt may be lost after a crash. Do not retry this step.",
            str(warning.exception),
        )
        with self.assertRaisesRegex(abstention_ledger.LedgerError, "exists"):
            mark_abstention.approve_google_send(receipt, inventory)
        self.assertEqual(
            (b"screen",), mark_abstention.consume_google_send(receipt, [b"screen"], **options)
        )

    def test_an_owner_knows_the_approval_was_consumed_if_directory_sync_fails(self) -> None:
        receipt = Path(self.enterContext(tempfile.TemporaryDirectory())) / "approval.json"
        options = self._review("review-batch-1")
        mark_abstention.approve_google_send(
            receipt, mark_abstention.prepare_google_send([b"screen"], **options)
        )
        with (
            mock.patch.object(abstention_ledger, "_codex_sync_dir", side_effect=OSError),
            self.assertRaises(abstention_ledger.LedgerError) as warning,
        ):
            mark_abstention.consume_google_send(receipt, [b"screen"], **options)
        self.assertEqual(
            "The Google send approval was consumed. The receipt directory failed to sync, "
            "so the receipt may be lost after a crash. Do not retry this step.",
            str(warning.exception),
        )
        with self.assertRaisesRegex(abstention_ledger.LedgerError, "exists"):
            mark_abstention.consume_google_send(receipt, [b"screen"], **options)

    def test_an_owner_knows_which_step_stands_when_staging_cleanup_fails(self) -> None:
        options = self._review("review-batch-1")
        inventory = mark_abstention.prepare_google_send([b"screen"], **options)

        def publish(receipt: Path, *, consumed: bool) -> None:
            if consumed:
                mark_abstention.consume_google_send(receipt, [b"screen"], **options)
            else:
                mark_abstention.approve_google_send(receipt, inventory)

        for consumed, status in ((False, "stands"), (True, "was consumed")):
            for sync_fails in (False, True):
                with (
                    self.subTest(consumed=consumed, sync_fails=sync_fails),
                    tempfile.TemporaryDirectory() as folder,
                ):
                    receipt = Path(folder, "approval.json")
                    if consumed:
                        mark_abstention.approve_google_send(receipt, inventory)

                    with (
                        mock.patch.object(os, "unlink", side_effect=OSError("cleanup")) as unlink,
                        mock.patch.object(
                            abstention_ledger,
                            "_codex_sync_dir",
                            side_effect=OSError("sync") if sync_fails else None,
                        ),
                        self.assertRaises(abstention_ledger.LedgerError) as warning,
                    ):
                        publish(receipt, consumed=consumed)
                    unlink.assert_called()
                    reason = (
                        "The receipt directory failed to sync, so the receipt may be lost after a crash."
                        if sync_fails
                        else "The receipt was saved, but staging cleanup failed."
                    )
                    self.assertEqual(
                        f"The Google send approval {status}. {reason} Do not retry this step.",
                        str(warning.exception),
                    )
                    with self.assertRaisesRegex(abstention_ledger.LedgerError, "exists"):
                        publish(receipt, consumed=consumed)

    def test_an_owner_can_tell_which_approval_was_spent(self) -> None:
        receipt = Path(self.enterContext(tempfile.TemporaryDirectory())) / "approval.json"
        options = self._review("review-batch-1")
        inventory = mark_abstention.prepare_google_send([b"screen"], **options)
        mark_abstention.approve_google_send(receipt, inventory)
        approval = json.loads(receipt.read_bytes())
        self.assertEqual(
            (b"screen",), mark_abstention.consume_google_send(receipt, [b"screen"], **options)
        )
        marker = receipt.with_name("approval.json.consumed")
        self.assertTrue(marker.is_file())
        self.assertEqual(
            {"approval_digest": abstention_ledger.digest(approval)}, json.loads(marker.read_bytes())
        )

    def test_a_reviewer_cannot_reuse_an_approval_spent_by_an_earlier_version(self) -> None:
        receipt = Path(self.enterContext(tempfile.TemporaryDirectory())) / "approval.json"
        options = self._review("review-batch-1")
        inventory = mark_abstention.prepare_google_send([b"screen"], **options)
        mark_abstention.approve_google_send(receipt, inventory)
        digest = abstention_ledger.digest(json.loads(receipt.read_bytes()))
        receipt.with_name("approval.json.consumed").write_text(
            json.dumps({"approval_digest": digest}), encoding="utf-8"
        )
        with self.assertRaisesRegex(abstention_ledger.LedgerError, "exists"):
            mark_abstention.consume_google_send(receipt, [b"screen"], **options)

    def test_a_reviewer_cannot_request_a_retired_model_or_the_wrong_effort(self) -> None:
        guidance = (
            "For AGY review, use gemini-4-hydrogen-medium with effort medium or "
            "gemini-4-hydrogen-high with effort high. "
            "See docs/abstention/README.md#agy-models-for-review-and-blind-marking"
        )
        for purpose in ("review-batch-1", "blind-marking"):
            for model, effort in (
                ("gemini-3.8-flash-medium", "medium"),
                ("gemini-3.8-flash-high", "high"),
                ("gemini-4-hydrogen-medium", "high"),
                ([], "high"),
            ):
                with (
                    self.subTest(purpose=purpose, model=model),
                    tempfile.TemporaryDirectory() as folder,
                ):
                    receipt = Path(folder) / "approval.json"
                    options: dict[str, Any] = {
                        "purpose": purpose,
                        "recipients": ["reviewer"],
                        "model": model,
                        "effort": effort,
                        "call_ceiling": 1,
                    }
                    inventory = {
                        **options,
                        "v": 1,
                        "provider": "Google",
                        "payload_digests": [hashlib.sha256(b"screen").hexdigest()],
                    }
                    with self.assertRaises(abstention_ledger.LedgerError) as error:
                        mark_abstention.approve_google_send(receipt, inventory)
                    self.assertFalse(receipt.exists())
                    self.assertIn(guidance, str(error.exception))
                    with self.assertRaises(abstention_ledger.LedgerError) as error:
                        mark_abstention.prepare_google_send([b"screen"], **options)
                    self.assertIn(guidance, str(error.exception))
                    with self.assertRaises(abstention_ledger.LedgerError) as error:
                        mark_abstention.consume_google_send(receipt, [b"screen"], **options)
                    self.assertIn(guidance, str(error.exception))

    def test_a_person_cannot_prepare_approve_or_resume_blind_marking_before_qualification(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as folder:
            receipt = Path(folder) / "mark.json"
            for effort in ("medium", "high"):
                options: dict[str, Any] = {
                    "purpose": "blind-marking",
                    "recipients": ["marker"],
                    "model": f"gemini-4-hydrogen-{effort}",
                    "effort": effort,
                    "call_ceiling": 1,
                }
                with (
                    self.subTest(effort=effort),
                    self.assertRaisesRegex(abstention_ledger.LedgerError, "paused"),
                ):
                    mark_abstention.prepare_google_send([b"screen"], **options)
                with (
                    self.subTest(approval=effort),
                    self.assertRaisesRegex(abstention_ledger.LedgerError, "paused"),
                ):
                    mark_abstention.approve_google_send(receipt, options)
                with (
                    self.subTest(resume=effort),
                    self.assertRaisesRegex(abstention_ledger.LedgerError, "paused"),
                ):
                    mark_abstention.consume_google_send(receipt, [b"screen"], **options)
                self.assertFalse(receipt.exists())

    def _assert_refused(self, field: str, value: object) -> None:
        inventory = mark_abstention.prepare_google_send(
            [b"first", b"second"],
            purpose="review-batch-1",
            recipients=["reviewer"],
            model="gemini-4-hydrogen-high",
            effort="high",
            call_ceiling=1,
        )
        inventory[field] = value
        with tempfile.TemporaryDirectory() as folder:
            receipt = Path(folder) / "approval.json"
            with self.assertRaisesRegex(
                abstention_ledger.LedgerError, f"{field}.*prepare_google_send.*review"
            ):
                mark_abstention.approve_google_send(receipt, inventory)
            self.assertFalse(receipt.exists())

    def test_a_reviewer_cannot_seal_even_one_malformed_payload_digest(self) -> None:
        for value in ("", None, "a" * 63, "a" * 65, "g" * 64, "A" * 64, "a" * 64 + "\n"):
            valid = hashlib.sha256(b"screen").hexdigest()
            for digests in (
                [value],
                [value, valid, valid],
                [valid, value, valid],
                [valid, valid, value],
            ):
                with self.subTest(digests=digests):
                    self._assert_refused("payload_digests", digests)

    def test_a_reviewer_must_supply_payload_digests_as_a_list(self) -> None:
        digest = hashlib.sha256(b"screen").hexdigest()
        for value in (digest, {digest: True}):
            with self.subTest(value=value):
                self._assert_refused("payload_digests", value)

    def test_a_reviewer_seals_only_the_draft_checked_at_approval(self) -> None:
        options: dict[str, Any] = {
            "purpose": "review-batch-1",
            "recipients": ["reviewer"],
            "model": "gemini-4-hydrogen-high",
            "effort": "high",
            "call_ceiling": 1,
        }
        reviewed = (b"first", b"reviewed")
        edited = (b"first", b"later edit")
        inventory = mark_abstention.prepare_google_send(reviewed, **options)
        later = mark_abstention.prepare_google_send(edited, **options)

        class Revisions(list[str]):
            read = False

            def __iter__(self) -> Iterator[str]:
                if self.read:
                    return iter(later["payload_digests"])
                self.read = True
                return super().__iter__()

        with tempfile.TemporaryDirectory() as folder:
            receipt = Path(folder) / "approval.json"
            draft = {**inventory, "payload_digests": Revisions(inventory["payload_digests"])}
            mark_abstention.approve_google_send(receipt, draft)
            self.assertEqual(json.loads(receipt.read_bytes())["inventory"], inventory)
            with self.assertRaises(abstention_ledger.LedgerError):
                mark_abstention.consume_google_send(receipt, edited, **options)
            self.assertEqual(
                mark_abstention.consume_google_send(receipt, reviewed, **options), reviewed
            )

    def test_a_reviewer_can_seal_only_a_purpose_offered_by_preparation(self) -> None:
        self._assert_refused("purpose", "review-batch-4")

    def test_a_reviewer_cannot_seal_an_incomplete_google_inventory(self) -> None:
        inventory = mark_abstention.prepare_google_send(
            [b"screen"],
            purpose="review-batch-1",
            recipients=["reviewer"],
            model="gemini-4-hydrogen-high",
            effort="high",
            call_ceiling=1,
        )
        for field in (
            "payload_digests",
            "purpose",
            "model",
            "effort",
            "empty",
            "string",
            "blank",
            "spaces",
        ):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as folder:
                receipt = Path(folder) / "approval.json"
                incomplete = inventory.copy()
                if field in ("blank", "spaces"):
                    incomplete["purpose"] = "" if field == "blank" else "  \t"
                elif field in ("empty", "string"):
                    incomplete["payload_digests"] = [] if field == "empty" else "digest"
                else:
                    del incomplete[field]
                with self.assertRaises(abstention_ledger.LedgerError) as error:
                    mark_abstention.approve_google_send(receipt, incomplete)
                self.assertFalse(receipt.exists())
                if field not in ("model", "effort"):
                    message = str(error.exception)
                    key = (
                        "purpose" if field in ("purpose", "blank", "spaces") else "payload_digests"
                    )
                    self.assertIn(key, message)
                    self.assertIn("prepare_google_send", message)
                    self.assertIn("review", message)

    def test_standalone_receipts_need_write_access_only_in_the_destination(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory
        with temporary_directory() as folder:
            destination = Path(folder, "approved")
            destination.mkdir()
            receipt = destination / "send.json"
            payloads = [b"screen"]
            options: dict[str, Any] = {
                "purpose": "review-batch-1",
                "recipients": ["reviewer"],
                "model": "gemini-4-hydrogen-high",
                "effort": "high",
                "call_ceiling": 1,
            }
            manifest = mark_abstention.prepare_google_send(payloads, **options)

            def writable_destination(**kwargs: Any) -> Any:
                if Path(kwargs["dir"]) != destination:
                    raise PermissionError("the parent of the destination is read-only")
                return temporary_directory(**kwargs)

            with mock.patch.object(
                tempfile, "TemporaryDirectory", side_effect=writable_destination
            ):
                mark_abstention.approve_google_send(receipt, manifest)
                self.assertEqual(
                    tuple(payloads),
                    mark_abstention.consume_google_send(receipt, payloads, **options),
                )

    def test_a_person_can_send_only_the_exact_approved_google_payloads_once(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            receipt = Path(folder) / "send.json"
            payloads = [b"redacted screen", b"review questions"]
            options: dict[str, Any] = {
                "purpose": "review-batch-2",
                "recipients": ["reviewer"],
                "model": "gemini-4-hydrogen-medium",
                "effort": "medium",
                "call_ceiling": 2,
            }
            manifest = mark_abstention.prepare_google_send(payloads, **options)
            mark_abstention.approve_google_send(receipt, manifest)
            self.assertNotIn("redacted screen", receipt.read_text())
            for changed in ([b"changed", payloads[1]], payloads[:1], list(reversed(payloads))):
                with self.assertRaises(abstention_ledger.LedgerError):
                    mark_abstention.consume_google_send(receipt, changed, **options)
            with self.assertRaises(abstention_ledger.LedgerError):
                mark_abstention.consume_google_send(
                    receipt, payloads, **dict(options, purpose="review-batch-1")
                )
            mark_abstention.consume_google_send(receipt, payloads, **options)
            with self.assertRaises(abstention_ledger.LedgerError):
                mark_abstention.consume_google_send(receipt, payloads, **options)
            with self.assertRaises(abstention_ledger.LedgerError):
                mark_abstention.approve_google_send(receipt, manifest)

    def test_a_person_cannot_replay_a_copied_google_send_approval(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            receipt = Path(folder) / "send.json"
            payloads = [b"screen"]
            options: dict[str, Any] = {
                "purpose": "review-batch-1",
                "recipients": ["reviewer"],
                "model": "gemini-4-hydrogen-high",
                "effort": "high",
                "call_ceiling": 1,
            }
            mark_abstention.approve_google_send(
                receipt, mark_abstention.prepare_google_send(payloads, **options)
            )
            copied = Path(folder) / "copied.json"
            copied.write_bytes(receipt.read_bytes())
            with self.assertRaises(abstention_ledger.LedgerError):
                mark_abstention.consume_google_send(copied, payloads, **options)

    def test_a_person_cannot_send_to_google_without_an_approval_artifact(self) -> None:
        with (
            tempfile.TemporaryDirectory() as folder,
            self.assertRaises(abstention_ledger.LedgerError),
        ):
            mark_abstention.consume_google_send(
                Path(folder) / "absent.json",
                [b"screen"],
                purpose="review-batch-1",
                recipients=["reviewer"],
                model="gemini-4-hydrogen-high",
                effort="high",
                call_ceiling=1,
            )


class CaseIdentityTest(unittest.TestCase):
    """v2 hashed the row's position in the board's session list.

    The board reorders on every state change, so a rebuild re-attached answers
    to different sessions. Measured on the real corpus: four of six ids
    collided with an unrelated session after a single shift.
    """

    def test_the_id_survives_a_reorder(self) -> None:
        first = mark_abstention._case_id("claude", "1b7958bc")
        again = mark_abstention._case_id("claude", "1b7958bc")
        self.assertEqual(first, again)

    def test_two_sessions_never_share_an_id(self) -> None:
        a = mark_abstention._case_id("claude", "1b7958bc")
        b = mark_abstention._case_id("claude", "09f68b92")
        self.assertNotEqual(a, b)

    def test_the_same_sid_on_two_harnesses_is_two_cases(self) -> None:
        self.assertNotEqual(
            mark_abstention._case_id("claude", "abc123"),
            mark_abstention._case_id("codex", "abc123"),
        )

    def test_the_id_carries_no_readable_session_identity(self) -> None:
        # The marks file is the half that gets committed.
        marked = mark_abstention._case_id("claude", "1b7958bc")
        self.assertNotIn("1b7958bc", marked)
        self.assertNotIn("claude", marked)


class FrozenMarksTest(unittest.TestCase):
    def test_minimal_replay_asks_against_both_yardsticks_on_a_work_harness(self) -> None:
        case = {
            "id": "abcd1234abcd1234",
            "harness": "pi",
            "sid": "s1",
            "row_snapshot": {"harness": "pi", "sid": "s1", "state": "working"},
            "producer_facts": [
                {
                    "fact_id": "w1",
                    "type": "work_result",
                    "summary": "wrote out.csv",
                    "at": 90.0,
                    "evidence": {"source": "record", "confidence": "exact"},
                    "source_session": {"harness": "pi", "sid": "s1"},
                }
            ],
        }
        body = {"v": 4, "goal": "FROZEN GOAL", "output": "FROZEN OUTPUT", "cases": [case]}
        with tempfile.TemporaryDirectory() as folder:
            cases = Path(folder, "cases.json")
            marks = Path(folder, "marks.json")
            cases.write_text(json.dumps(body))
            with (
                mock.patch.object(mark_abstention, "CASES_PATH", str(cases)),
                mock.patch.object(mark_abstention, "MARKS_PATH", str(marks)),
                mock.patch.object(mark_abstention, "_ask", side_effect=["judge", "judge"]) as ask,
                mock.patch("builtins.print"),
            ):
                self.assertEqual(0, mark_abstention.mark())
            self.assertEqual(2, ask.call_count)
            self.assertIn("FROZEN GOAL", ask.call_args_list[0].args[0])
            self.assertIn("FROZEN OUTPUT", ask.call_args_list[1].args[0])
            self.assertEqual("judge", json.loads(marks.read_text())["marks"][case["id"]]["output"])

    def test_a_mark_is_bound_to_the_packet_and_the_actual_ledger_is_shown(self) -> None:
        case = {
            "id": "abcd1234abcd1234",
            "harness": "codex",
            "sid": "s1",
            "end_shape": "still running",
            "citable": 1,
            "reached": True,
            "work_results": 0,
            "producer_facts": [
                {
                    "fact_id": "f1",
                    "type": "user_message",
                    "summary": "ACTUAL FROZEN FACT",
                    "evidence": {"source": "transcript", "confidence": "exact"},
                    "source_session": {"harness": "codex", "sid": "s1"},
                    "at": 90.0,
                }
            ],
        }
        body = {"v": 4, "goal": "FROZEN GOAL", "output": "FROZEN OUTPUT", "cases": [case]}
        printed: list[str] = []
        with tempfile.TemporaryDirectory() as folder:
            cases = Path(folder, "cases.json")
            marks = Path(folder, "marks.json")
            cases.write_text(json.dumps(body))
            with (
                mock.patch.object(mark_abstention, "CASES_PATH", str(cases)),
                mock.patch.object(mark_abstention, "MARKS_PATH", str(marks)),
                mock.patch.object(mark_abstention, "_ask", return_value="abstain") as ask,
                mock.patch("builtins.print", side_effect=_collect(printed)),
            ):
                self.assertEqual(0, mark_abstention.mark())
                saved = marks.read_bytes()
                self.assertEqual(
                    mark_abstention.cases_digest(body), json.loads(saved)["cases_digest"]
                )
                self.assertEqual(1, ask.call_count)
                # The same identities with changed evidence must not inherit the key.
                body["goal"] = "CHANGED GOAL"
                cases.write_text(json.dumps(body))
                self.assertEqual(1, mark_abstention.mark())
                self.assertEqual(saved, marks.read_bytes())
                self.assertEqual(1, ask.call_count)
        for text in ("ACTUAL FROZEN FACT", "FROZEN GOAL", "FROZEN OUTPUT"):
            self.assertIn(text, "\n".join(printed))


class EndShapeTest(unittest.TestCase):
    """The three ways a session stops, which a reading treats differently."""

    def test_an_observed_end_wins_over_everything(self) -> None:
        row = {"ended_at": 1.0, "state": "working", "finished_at": 2.0}
        self.assertEqual("session end observed", mark_abstention._end_shape(row))

    def test_a_working_row_is_running_even_with_a_stale_turn_stop(self) -> None:
        # The producer reads it that way, and a display that said "this stopped"
        # above "now working" invited exactly the wrong mark.
        row = {"ended_at": None, "state": "working", "finished_at": 2.0}
        self.assertEqual("still running", mark_abstention._end_shape(row))

    def test_quiet_with_no_end_is_not_an_end(self) -> None:
        row = {"ended_at": None, "state": "idle", "finished_at": None}
        self.assertEqual("went quiet, no end observed", mark_abstention._end_shape(row))


class TheOutputQuestionIsNotAskedWhereTheRulingFixesItTest(unittest.TestCase):
    """Half of v2's prompts asked the marker to transcribe a constant.

    The Expected Output constraint is only put to the model on a harness that
    publishes a demonstrated work result. Asking about a Claude session is not a
    question, and the unanimity guard then punished the correct answer.
    """

    def test_only_a_case_whose_frozen_ledger_shows_work_is_asked(self) -> None:
        def case(harness: str, fact_type: str) -> dict[str, Any]:
            fact = {
                "fact_id": "f1",
                "type": fact_type,
                "subject": "check",
                "result": "passed",
                "summary": "wrote out.csv",
                "at": 90.0,
                "evidence": {"source": "record", "confidence": "exact"},
                "source_session": {"harness": harness, "sid": "s1"},
            }
            return {"harness": harness, "sid": "s1", "producer_facts": [fact]}

        body = {"v": 4, "output": "a CSV"}
        self.assertTrue(mark_abstention._mark_asks_output(body, case("pi", "work_result")))
        self.assertFalse(mark_abstention._mark_asks_output(body, case("pi", "user_message")))
        # This tool never grants tool output, so a Claude Code check is not read.
        self.assertFalse(mark_abstention._mark_asks_output(body, case("claude", "tool_report")))

    def test_the_guard_ignores_a_column_the_corpus_cannot_vary(self) -> None:
        cases = [{"id": f"c{i}", "asks_output": False} for i in range(10)]
        entries = {f"c{i}": {"goal": "judge", "output": "abstain"} for i in range(10)}
        printed: list[str] = []
        with mock.patch("builtins.print", _collect(printed)):
            mark_abstention._warn_if_unanimous(entries, cases)
        joined = "\n".join(printed)
        self.assertIn("on goal", joined)
        self.assertNotIn("on output", joined)

    def test_the_guard_does_not_fire_on_a_handful_of_marks(self) -> None:
        cases = [{"id": "c1", "asks_output": True}, {"id": "c2", "asks_output": True}]
        entries = {k: {"goal": "judge", "output": "judge"} for k in ("c1", "c2")}
        printed: list[str] = []
        with mock.patch("builtins.print", _collect(printed)):
            mark_abstention._warn_if_unanimous(entries, cases)
        self.assertEqual([], printed)


class ReadingAFileAPersonCanBreakTest(unittest.TestCase):
    """v2 raised a traceback on four ordinary file states.

    The network path was careful and the disk path, which holds the artefact,
    was not.
    """

    def _in_temp(self, body: str) -> str:
        handle = tempfile.NamedTemporaryFile(  # noqa: SIM115 - must outlive this call
            "w", suffix=".json", delete=False
        )
        handle.write(body)
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def test_a_truncated_file_is_a_message_not_a_traceback(self) -> None:
        with mock.patch("builtins.print"):
            self.assertEqual({}, mark_abstention._load(self._in_temp("{not json")))

    def test_a_json_list_is_refused_rather_than_coerced(self) -> None:
        with mock.patch("builtins.print"):
            self.assertEqual({}, mark_abstention._load(self._in_temp("[1, 2, 3]")))

    def test_an_absent_file_is_simply_empty(self) -> None:
        self.assertEqual({}, mark_abstention._load("/nonexistent/nowhere.json"))

    def test_a_half_written_mark_is_not_a_mark(self) -> None:
        body = {"marks": {"a": {"goal": "judge", "output": "abstain"}, "b": {"goal": "judge"}}}
        self.assertEqual({"a"}, set(mark_abstention._marks(body)))

    def test_marks_that_are_not_a_mapping_are_dropped(self) -> None:
        self.assertEqual({}, mark_abstention._marks({"marks": ["judge"]}))


class WritingIsAtomicTest(unittest.TestCase):
    """v2 truncated in place, so an interrupt lost every mark already given."""

    def test_the_temp_file_is_gone_and_the_mode_is_owner_only(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "nested", "marks.json")
            mark_abstention._write(path, {"v": 2, "marks": {}})
            self.assertTrue(os.path.exists(path))
            self.assertFalse(os.path.exists(f"{path}.tmp"))
            if os.name != "nt":
                self.assertEqual(0o600, os.stat(path).st_mode & 0o777)

    def test_a_rewrite_replaces_rather_than_appends(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "marks.json")
            mark_abstention._write(path, {"marks": {"a": 1}})
            mark_abstention._write(path, {"marks": {"b": 2}})
            with open(path, encoding="utf-8") as handle:
                self.assertEqual({"b": 2}, json.load(handle)["marks"])


class BuildRefusesToProduceAKeyThatVerifiesNothingTest(unittest.TestCase):
    """v2 reported success three times in a row over an empty corpus."""

    def _build(self, payload: Any, *, marks: dict[str, Any] | None = None) -> tuple[int, str]:
        printed: list[str] = []
        with (
            tempfile.TemporaryDirectory() as root,
            mock.patch.object(mark_abstention, "CASES_PATH", os.path.join(root, "cases.json")),
            mock.patch.object(mark_abstention, "MARKS_PATH", os.path.join(root, "marks.json")),
            mock.patch.object(mark_abstention, "_get", lambda *_a, **_k: payload),
            mock.patch("builtins.print", _collect(printed)),
        ):
            if marks:
                mark_abstention._write(os.path.join(root, "marks.json"), {"marks": marks})
            code = mark_abstention.build(4553)
            wrote = os.path.exists(os.path.join(root, "cases.json"))
        self.assertFalse(wrote and code != 0, "a failed build must write nothing")
        return code, "\n".join(printed)

    def test_an_empty_board_writes_nothing_and_fails(self) -> None:
        code, said = self._build({"sessions": []})
        self.assertEqual(1, code)
        self.assertIn("no sessions", said)

    def test_a_rebuild_that_would_orphan_marks_refuses(self) -> None:
        payload = {"sessions": [{"harness": "claude", "sid": "aaa", "project": "p"}]}
        stale = {"deadbeefdeadbeef": {"goal": "judge", "output": "abstain"}}
        code, said = self._build(payload, marks=stale)
        self.assertEqual(1, code)
        self.assertIn("--force", said)


class ADegenerateCorpusIsCalledOutTest(unittest.TestCase):
    """One case differing from twenty is not variation.

    The first version of this check asked only whether the count was non-zero,
    which a 21 case corpus with a single evidence bearing case passed while
    still being twenty near identical screens.
    """

    def _build(self, rows: list[dict[str, Any]], facts: int) -> str:
        printed: list[str] = []
        with (
            tempfile.TemporaryDirectory() as root,
            mock.patch.object(mark_abstention, "CASES_PATH", os.path.join(root, "cases.json")),
            mock.patch.object(mark_abstention, "MARKS_PATH", os.path.join(root, "marks.json")),
            mock.patch.object(mark_abstention, "_get", lambda *_a, **_k: {"sessions": rows}),
            mock.patch.object(
                mark_abstention,
                "_ledger",
                lambda _p, case: {
                    "facts": facts if case["sid"] == "s0" else 0,
                    "citable": facts if case["sid"] == "s0" else 0,
                    "work_results": 0,
                    "reached": True,
                },
            ),
            mock.patch("builtins.print", _collect(printed)),
        ):
            mark_abstention.build(4553)
        return "\n".join(printed)

    def test_one_case_in_twenty_is_still_called_thin(self) -> None:
        # Two end shapes on purpose, so the shapes branch of the warning cannot
        # fire and only the proportion of evidence bearing cases is under test.
        # Without this the assertion passes against a guard that merely checks
        # the count is non-zero, which is the defect being fixed.
        rows: list[dict[str, Any]] = [
            {"harness": "claude", "sid": f"s{i}", "project": "p", "state": "idle", "ended_at": 1}
            for i in range(21)
        ]
        rows[0] = {"harness": "claude", "sid": "s0", "project": "p", "state": "working"}
        said = self._build(rows, facts=13)
        self.assertIn("does not vary", said)


class TheEvidenceCountIsTheOneTheProducerWouldReadTest(unittest.TestCase):
    """The screen answers "does that ledger hold anything citable" or nothing.

    v3 counted a fact citable on `type` and `summary`, and scoped the list with
    `fact["sid"]` -- a key `project_context` does not write, so the filter
    admitted everything the endpoint returned. The producer needs a named
    evidence source as well and scopes on `source_session`, and the shape with
    a confidence and no source is one `reading_ledger.build_ledger`'s own comment
    records seeing. A marker told "1 citable fact" marks a session the producer
    then refuses before the model, and that pair counts for neither side.
    """

    SESSION: ClassVar[dict[str, str]] = {"harness": "claude", "sid": "s1"}

    def _count(self, facts: list[dict[str, Any]]) -> dict[str, Any]:
        with mock.patch.object(
            mark_abstention, "_get", lambda *_a, **_k: {"semantic": {"facts": facts}}
        ):
            return mark_abstention._ledger(4553, {"project_key": "p", **self.SESSION})

    @staticmethod
    def _fact(**over: Any) -> dict[str, Any]:
        fact: dict[str, Any] = {
            "fact_id": "f1",
            "type": "user_message",
            "summary": "did the thing",
            "evidence": {"source": "transcript", "confidence": "exact"},
            "source_session": dict(TheEvidenceCountIsTheOneTheProducerWouldReadTest.SESSION),
        }
        fact.update(over)
        return fact

    def test_a_fact_the_resolver_could_cite_is_counted(self) -> None:
        self.assertEqual(1, self._count([self._fact()])["citable"])

    def test_a_confidence_with_no_named_source_is_not_citable(self) -> None:
        thin = self._fact(evidence={"confidence": "low"})
        self.assertEqual(0, self._count([thin])["citable"])

    def test_another_sessions_fact_is_not_this_sessions_evidence(self) -> None:
        theirs = self._fact(source_session={"harness": "claude", "sid": "s2"})
        self.assertEqual(0, self._count([theirs])["citable"])

    def test_the_count_is_whatever_the_producer_would_read(self) -> None:
        # The binding assertion: the two rules are the same rule, so a change
        # to either side has to move both. Without it the three cases above
        # can be satisfied by a second copy of the producer's rule that then
        # drifts from it.
        reading_ledger = mark_abstention._reading("reading_ledger")
        facts = [
            self._fact(),
            self._fact(fact_id="f2", evidence={"confidence": "low"}),
            self._fact(fact_id="f3", source_session={"harness": "claude", "sid": "s2"}),
            self._fact(fact_id="f4", type="work_result"),
        ]
        entries = reading_ledger.build_ledger(facts, self.SESSION["harness"], self.SESSION["sid"])
        wanted = sum(1 for entry in entries if reading_ledger._citable(entry))
        self.assertEqual(wanted, self._count(facts)["citable"])
        self.assertEqual(2, wanted)

    def test_a_work_result_is_counted_only_while_it_stays_citable(self) -> None:
        # The OUTPUT question turns on this number, and a thin work_result is
        # no more citable than a thin user_message.
        # A work result is work on Pi, the harness that publishes one.
        pi = {"harness": "pi", "sid": "s1"}
        thin = self._fact(type="work_result", evidence={"confidence": "low"}, source_session=pi)
        work = self._fact(type="work_result", source_session=pi)
        with mock.patch.object(self, "SESSION", pi):
            self.assertEqual(0, self._count([thin])["work_results"])
            self.assertEqual(1, self._count([work])["work_results"])
        # On Claude Code the same type is not work: its work is a tool report.
        self.assertEqual(0, self._count([self._fact(type="work_result")])["work_results"])


class TheDocstringDoesNotClaimWhatTheCodeLacksTest(unittest.TestCase):
    """This repository's recorded failure mode is a comment that is not so."""

    SOURCE = mark_abstention.__doc__ or ""

    def test_it_does_not_still_claim_the_history_store(self) -> None:
        # v1's source, repudiated by v2's build and left in the module header.
        self.assertNotIn("from the local history store", self.SOURCE)

    def test_the_scorer_contract_is_written_down(self) -> None:
        # A producer handed a session with no stored revision refuses it before
        # reading any evidence, so how a case gets scored cannot be left out.
        self.assertIn("nothing-typed", self.SOURCE)

    def test_no_dead_module_state_survived_the_rewrite(self) -> None:
        for gone in ("HISTORY_PATH", "_entries"):
            self.assertFalse(hasattr(mark_abstention, gone), f"{gone} is dead and still here")


def _built(case_id: str, **fields: Any) -> dict[str, Any]:
    """A case as `--build` writes one, format 3."""
    return {
        "id": case_id,
        "harness": "codex",
        "sid": "s1",
        "end_shape": "still running",
        "facts": 0,
        "citable": 0,
        "work_results": 0,
        "reached": True,
        "asks_output": False,
        **fields,
    }


class _Home(unittest.TestCase):
    """A packet in a home that `~` stands for, and a way to run either mode against it."""

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        folder = self.home / ".compass" / "abstention-claude-2026-09-27"
        folder.mkdir(parents=True)
        self.cases = folder / "abstention-cases.json"
        self.marks = folder / "abstention-marks.json"

    def run_mode(
        self, body: dict[str, Any], mode: Callable[[], int], *, default_home: bool = False
    ) -> tuple[int, list[str], Any]:
        self.cases.write_text(json.dumps(body))
        printed: list[str] = []
        with (
            mock.patch.object(abstention_ledger, "real_home", return_value=str(self.home)),
            mock.patch.object(mark_abstention, "CASES_PATH", str(self.cases)),
            mock.patch.object(mark_abstention, "MARKS_PATH", str(self.marks)),
            mock.patch.object(mark_abstention, "DEFAULT_HOME", default_home),
            mock.patch.object(mark_abstention, "_ask", return_value=None) as ask,
            mock.patch("builtins.print", side_effect=_collect(printed)),
        ):
            code = mode()
        return code, printed, ask


class ThePacketReadIsNamedFirstTest(_Home):
    """The owner posted a 23 case report from the default home as his marks for a 13 case packet."""

    WANT = "Packet: ~/.compass/abstention-claude-2026-09-27/abstention-cases.json (2 cases)"

    def body(self) -> dict[str, Any]:
        return {"v": 3, "cases": [_built("a" * 16), _built("b" * 16, sid="s2")]}

    def test_the_report_names_the_packet_on_its_first_line(self) -> None:
        code, printed, _ask = self.run_mode(self.body(), mark_abstention.report)
        self.assertEqual(0, code)
        self.assertEqual(self.WANT, printed[0])
        self.assertNotIn("COMPASS_HOME", "\n".join(printed))

    def test_marking_names_the_packet_on_its_first_line(self) -> None:
        _code, printed, _ask = self.run_mode(self.body(), mark_abstention.mark)
        self.assertEqual(self.WANT, printed[0])

    def test_the_default_home_is_called_out_when_compass_home_is_unset(self) -> None:
        for mode in (mark_abstention.report, mark_abstention.mark):
            with self.subTest(mode=mode.__name__):
                _code, printed, _ask = self.run_mode(self.body(), mode, default_home=True)
                self.assertEqual(self.WANT, printed[0])
                self.assertIn("COMPASS_HOME is not set", printed[1])
                self.assertIn("default home", printed[1])

    def test_the_default_home_follows_the_environment_at_import(self) -> None:
        self.assertEqual(not os.environ.get("COMPASS_HOME"), mark_abstention.DEFAULT_HOME)


class AMismatchedPacketIsRefusedBeforeItIsShownTest(_Home):
    """A checkout 24 commits behind died on `KeyError: 'end_shape'` at `_show`."""

    def assert_refused(self, body: dict[str, Any], *named: str) -> None:
        for mode in (mark_abstention.mark, mark_abstention.report):
            with self.subTest(mode=mode.__name__):
                code, printed, ask = self.run_mode(body, mode)
                said = "\n".join(printed)
                self.assertEqual(1, code, said)
                self.assertEqual(0, ask.call_count)
                self.assertTrue(printed[0].startswith("Packet: ~/.compass/"), printed[0])
                self.assertIn("frozen by a different version of these scripts", said)
                self.assertIn("git pull", said)
                self.assertNotIn("=" * 72, said)
                self.assertFalse(self.marks.exists())
                for word in named:
                    self.assertIn(word, said)

    def test_a_built_case_without_its_end_shape_is_refused(self) -> None:
        case = _built("a" * 16)
        del case["end_shape"]
        self.assert_refused({"v": 3, "cases": [case]}, "end_shape", "a" * 16)

    def test_a_format_this_version_does_not_know_is_refused(self) -> None:
        self.assert_refused({"v": 7, "cases": [_built("a" * 16)]}, "format 7")

    def test_a_packet_with_no_format_is_refused(self) -> None:
        self.assert_refused({"cases": [_built("a" * 16)]}, "no case format")

    def test_a_frozen_claude_case_without_its_parser_stamp_is_refused(self) -> None:
        case = {
            "id": "a" * 16,
            "harness": "claude",
            "sid": "s1",
            "origin": "recorded",
            "captured_at": 110.0,
            "row_snapshot": {"harness": "claude", "sid": "s1", "state": "working"},
            "intent": {"goal": "g", "lines": [{"text": "t"}]},
            "producer_facts": [],
            "unconfirmed": [],
            "tool_output": {"tails": {}, "changed_after": []},
        }
        self.assert_refused({"v": 5, "cases": [case]}, "transcript_bytes", "parser")

    def test_a_case_that_is_not_an_object_is_refused(self) -> None:
        self.assert_refused({"v": 3, "cases": [_built("a" * 16), "b"]}, "case 2")

    def test_a_whole_packet_is_still_marked(self) -> None:
        code, _printed, ask = self.run_mode(
            {"v": 3, "cases": [_built("a" * 16)]}, mark_abstention.mark
        )
        self.assertEqual(0, code)
        self.assertEqual(1, ask.call_count)

    def test_the_screen_itself_never_indexes_an_optional_field(self) -> None:
        printed: list[str] = []
        with mock.patch("builtins.print", side_effect=_collect(printed)):
            mark_abstention._show({}, "1/1")
            mark_abstention._show({"reached": True, "citable": 2}, "1/1")
        self.assertIn("2 citable facts, 0 of them showing work done", "\n".join(printed))


if __name__ == "__main__":
    unittest.main()


class IncompleteFrozenCheckTest(unittest.TestCase):
    def test_the_frozen_pair_withholds_a_consistent_without_claiming_a_change(self) -> None:
        case = {
            "harness": "claude",
            "sid": "s1",
            "tool_output": {
                "tails": {},
                "changed_after": [],
                "read_incomplete": [["call-1", "pytest"]],
            },
            "producer_facts": [
                {
                    "fact_id": "c1",
                    "type": "tool_report",
                    "subject": "check",
                    "summary": "pytest",
                    "result": "passed",
                    "result_source": "flag",
                    "at": 95.0,
                    "branch": {"record_id": "call-1"},
                    "source_session": {"harness": "claude", "sid": "s1"},
                    "evidence": {
                        "source": "Claude Bash call and paired result",
                        "confidence": "exact",
                    },
                }
            ],
        }
        (entry,) = mark_abstention.case_ledger({"v": 5}, case)
        reading_rules = mark_abstention._reading("reading_rules")
        reading_wording = mark_abstention._reading("reading_wording")
        self.assertFalse(
            reading_rules.check_supports(entry, reading_wording.RESULT_CONSISTENT, 50.0)
        )
        self.assertIs(False, entry["changed_after"])
        self.assertIs(True, entry.get("read_incomplete"))
        self.assertIn("work record was not read", entry["summary"])


class APersonsQualificationCoversCompassTurnDetectionTest(unittest.TestCase):
    def test_a_person_cannot_reuse_a_parser_stamp_after_the_compass_turn_guard_changes(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as folder:
            runtime = Path(folder, "compass_runtime")
            runtime.mkdir()
            source = Path(mark_abstention._SKILL, "compass_runtime")
            for name in {*mark_abstention._PARSER_FILES, "compass_turns.py"}:
                (runtime / name).parent.mkdir(exist_ok=True)
                (runtime / name).write_bytes((source / name).read_bytes())
            with mock.patch.object(mark_abstention, "_SKILL", folder):
                before = mark_abstention.parser_digest()
                guard = runtime / "compass_turns.py"
                text = guard.read_text()
                changed = text.replace("start <= at", "start < at")
                self.assertNotEqual(text, changed)
                guard.write_text(changed)
                self.assertNotEqual(before, mark_abstention.parser_digest())


class CodexPacketSourceTest(unittest.TestCase):
    """A person's permission cannot substitute for independently recorded sources."""

    def setUp(self) -> None:
        if TYPE_CHECKING:
            from tests import codex_source_support as support  # noqa: PLC0415
        else:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import codex_source_support as support  # noqa: PLC0415

        self.support = support
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.root = self.home / "codex/sessions"
        self.path = support.rollout(self.root)
        self.config = support.config(self.home)
        self.entry = support.entry(self.root, self.path)

    def freeze(self) -> dict[str, Any]:
        return mark_abstention.freeze_case(
            self.config, self.entry, [], observations=(), ends=(), production_reading=True
        )

    def reasons(self, case: dict[str, Any]) -> list[str]:
        return mark_abstention.provenance(
            case,
            observations=(),
            ends=(),
            index={self.support.SID: str(self.path)},
            config=self.config,
        )

    def test_a_person_can_freeze_and_revalidate_without_a_dashboard_or_model(self) -> None:
        case = self.freeze()
        self.assertEqual(case["origin"], "recorded")
        self.assertEqual(self.reasons(case), [])
        self.assertEqual(case["intent"]["n"], 3)
        self.assertEqual(case["lifecycle_from"], "codex-transcript")
        self.assertEqual(len(case["production_reading"]["prompt_digest"]), 64)
        self.assertEqual(mark_abstention.packet_mismatch({"v": 6, "cases": [case]}), "")
        self.assertTrue(mark_abstention.is_intent_packet({"v": 6}))
        self.assertTrue(mark_abstention.case_checks({"v": 6}, case)[0])

    def test_a_person_can_append_later_work_without_rewriting_the_frozen_past(self) -> None:
        case = self.freeze()
        with self.path.open("a") as f:
            f.write(json.dumps(self.support.command(40, 1)) + "\n")
        self.assertEqual(self.reasons(case), [])

    def test_a_person_cannot_substitute_identity_or_mutate_or_truncate_the_prefix(self) -> None:
        case = self.freeze()
        original = self.path.read_bytes()
        for changed in (
            original.replace(self.support.SID.encode(), self.support.CHILD.encode()),
            original.replace(b"Please repair", b"Please ignore"),
            original[:100],
        ):
            with self.subTest(change=len(changed)):
                self.path.write_bytes(changed)
                self.assertTrue(self.reasons(case))
                self.path.write_bytes(original)

    def test_a_person_cannot_drop_checks_messages_or_change_the_saved_intent(self) -> None:
        case = self.freeze()
        import copy  # noqa: PLC0415

        for field in (
            "producer_facts",
            "tool_output",
            "intent",
            "row_snapshot",
            "sources",
            "parser",
            "production_reading",
        ):
            changed = copy.deepcopy(case)
            if field == "parser":
                changed[field] = "stale"
            elif field == "producer_facts":
                changed[field] = changed[field][1:]
            else:
                changed[field] = {}
            with self.subTest(field=field):
                self.assertTrue(self.reasons(changed))

    def test_a_person_cannot_omit_a_child_or_its_failure(self) -> None:
        child = self.support.rollout(self.root, sid=self.support.CHILD, parent=self.support.SID)
        with self.assertRaisesRegex(mark_abstention.FreezeError, "children"):
            self.freeze()
        self.entry["children"] = [str(child)]
        case = self.freeze()
        self.assertEqual(len(case["sources"]["children"]), 1)
        self.assertEqual(self.reasons(case), [])
        child.write_text(child.read_text().replace('"exit_code": 1', '"exit_code": 0'))
        self.assertTrue(self.reasons(case))

    def test_a_person_can_freeze_a_session_whose_subagents_record_its_id_as_their_session(
        self,
    ) -> None:
        grandchild = "00000000-0000-4000-8000-000000000003"
        child = self.support.rollout(self.root, sid=self.support.CHILD, parent=self.support.SID)
        nested = self.support.rollout(self.root, sid=grandchild, parent=self.support.CHILD)
        self.entry["children"] = [str(child), str(nested)]
        case = self.freeze()
        self.assertEqual(len(case["sources"]["children"]), 2)
        self.assertEqual(self.reasons(case), [])

    def test_a_person_is_not_blocked_by_another_sessions_subagents_in_the_store(self) -> None:
        other = "00000000-0000-4000-8000-0000000000aa"
        self.support.rollout(self.root / "other", sid=other)
        self.support.rollout(
            self.root / "other",
            sid="00000000-0000-4000-8000-0000000000ab",
            parent=other,
            session=other,
        )
        case = self.freeze()
        self.assertEqual(case["sources"]["children"], [])
        self.assertEqual(self.reasons(case), [])

    def test_a_person_cannot_admit_a_descendant_that_names_another_session(self) -> None:
        child = self.support.rollout(
            self.root,
            sid=self.support.CHILD,
            parent=self.support.SID,
            session="00000000-0000-4000-8000-0000000000aa",
        )
        self.entry["children"] = [str(child)]
        with self.assertRaisesRegex(mark_abstention.FreezeError, "identity-unconfirmed"):
            self.freeze()

    def test_a_person_cannot_select_a_root_that_misstates_its_own_session(self) -> None:
        rows = [json.loads(line) for line in self.path.read_text().splitlines()]
        rows[0]["payload"]["session_id"] = "00000000-0000-4000-8000-0000000000aa"
        self.support.write(self.path, rows)
        with self.assertRaisesRegex(mark_abstention.FreezeError, "identity-unconfirmed"):
            self.freeze()

    def test_a_person_sees_why_an_older_message_could_not_be_attributed(self) -> None:
        row = self.support.message(
            "<codex_internal_context>injected</codex_internal_context>", tagged=False, delta=2
        )
        rows = [json.loads(line) for line in self.path.read_text().splitlines()]
        rows.insert(3, row)
        self.support.write(self.path, rows)
        case = self.freeze()
        self.assertEqual(case["message_refusals"][0]["reason"], "person-authorship-unconfirmed")
        self.assertNotIn("injected", json.dumps(case))
        self.assertEqual(self.reasons(case), [])

    def test_a_person_is_not_credited_with_untagged_wrappers_or_compaction_or_mixed_text(
        self,
    ) -> None:
        bodies = (
            "<user_instructions>PRIVATE-INJECTED</user_instructions>",
            (
                "Another language model started to solve this problem and produced a summary "
                "of its thinking process. Here is the summary: PRIVATE-INJECTED"
            ),
            "fix it",
            "\ufeff  <unknown_wrapper>PRIVATE-INJECTED</unknown_wrapper>",
        )
        for index, body in enumerate(bodies):
            with self.subTest(shape=index):
                self.support.rollout(self.root)
                # Live Analyze can treat some of these shapes as directions.
                # Before the Intent window, their attribution can be tested on a frozen case.
                row = self.support.message(body, tagged=False, delta=0.75)
                if index == 2:
                    row["payload"]["content"].append(
                        {
                            "type": "input_text",
                            "text": "<environment_context><cwd>/PRIVATE-INJECTED</cwd></environment_context>",
                        }
                    )
                rows = [json.loads(line) for line in self.path.read_text().splitlines()]
                rows.insert(2, row)
                self.support.write(self.path, rows)
                case = self.freeze()
                self.assertEqual(
                    [refusal["reason"] for refusal in case["message_refusals"]],
                    ["person-authorship-unconfirmed"],
                )
                self.assertEqual(
                    [self.support.AT + 1],
                    [
                        fact["at"]
                        for fact in case["producer_facts"]
                        if fact["type"] == "user_message"
                    ],
                )
                self.assertNotIn("PRIVATE-INJECTED", json.dumps(case))
                self.assertEqual(self.reasons(case), [])

    def test_a_person_cannot_freeze_when_an_unrelated_candidate_head_is_untimed(self) -> None:
        other = self.support.rollout(self.root, sid=self.support.CHILD)
        rows = [json.loads(line) for line in other.read_text().splitlines()]
        rows[0].pop("timestamp")
        self.support.write(other, rows)
        with self.assertRaisesRegex(mark_abstention.FreezeError, "^codex-source-head-untimed$"):
            self.freeze()

    def test_a_person_cannot_skip_an_unrelated_blocking_rollout_during_discovery(self) -> None:
        other = self.support.rollout(self.root, sid=self.support.CHILD)
        rows = [json.loads(line) for line in other.read_text().splitlines()]
        rows[0]["payload"]["cwd"] = "x" * 70000
        oversized = json.dumps(rows[0]) + "\n"
        for raw, token in (
            (oversized, "codex-source-head-too-large"),
            ("", "codex-source-unconfirmed"),
            ('{"type":"legacy"}\n', "codex-source-identity-unconfirmed"),
        ):
            with self.subTest(token=token):
                other.write_text(raw)
                with self.assertRaisesRegex(mark_abstention.FreezeError, "^" + token + "$"):
                    self.freeze()

    def test_a_person_is_directed_to_freeze_codex_before_legacy_checks_can_be_lost(self) -> None:
        with (
            mock.patch.object(mark_abstention, "_load", return_value={"cases": [self.entry]}),
            mock.patch.object(mark_abstention, "_runtime_config", return_value=self.config),
            mock.patch.object(mark_abstention, "_observed_stores", return_value=((), ())),
            mock.patch.object(mark_abstention, "_session_facts", return_value=[]),
            mock.patch.object(mark_abstention, "_write") as written,
            mock.patch("builtins.print") as printed,
        ):
            self.assertEqual(mark_abstention.freeze(1, "synthetic-spec"), 1)
        written.assert_not_called()
        self.assertIn("codex-requires--freeze-codex", str(printed.call_args_list))

    def test_a_person_gets_a_closed_refusal_for_malformed_codex_case_entries(self) -> None:
        spec = self.home / "PRIVATE-SPEC-MARKER.json"
        packet = self.home / "packet/cases.json"
        for entry in (None, [], ["PRIVATE-CONTENT-MARKER"], "PRIVATE-CONTENT-MARKER", 7):
            with self.subTest(shape=type(entry).__name__):
                spec.write_text(json.dumps({"cases": [entry]}))
                with (
                    mock.patch.object(mark_abstention, "CASES_PATH", str(packet)),
                    mock.patch.object(mark_abstention, "_runtime_config", return_value=self.config),
                    mock.patch("builtins.print") as printed,
                ):
                    self.assertEqual(mark_abstention.main(["--freeze-codex", str(spec)]), 1)
                self.assertIn("codex-source-unconfirmed", str(printed.call_args_list))
                for private in (str(self.home), "PRIVATE-", "Traceback", "AttributeError"):
                    self.assertNotIn(private, str(printed.call_args_list))
                self.assertFalse(packet.exists())

    def test_a_person_cannot_vouch_a_source_outside_the_selected_native_store(self) -> None:
        self.entry["sessions_root"] = str(self.home / "elsewhere")
        with self.assertRaisesRegex(mark_abstention.FreezeError, "source"):
            self.freeze()

    def test_a_person_gets_the_actual_selected_prompt_and_refuses_a_changed_selection(self) -> None:
        case = self.freeze()
        rows = mark_abstention.case_ledger({"v": 6}, case)
        wanted = [row for row in rows if row["type"] == "user_message"]
        lookup = mark_abstention.native_case_person_lookup(
            case, config=self.config, index={self.support.SID: str(self.path)}
        )
        assert lookup is not None
        self.assertTrue(lookup(wanted))
        with self.assertRaisesRegex(mark_abstention.FreezeError, "selection"):
            lookup([])

    def test_a_person_cannot_use_codex_as_a_reviewed_claude_export(self) -> None:
        case = self.freeze()
        case["reviewed_export"] = {}
        self.assertIn("codex-export-unsupported", self.reasons(case))

    def test_a_person_can_run_the_offline_command_with_only_explicit_temporary_sources(
        self,
    ) -> None:
        spec = self.home / "spec.json"
        spec.write_text(json.dumps({"cases": [self.entry]}))
        packet = self.home / "packet/cases.json"
        with (
            mock.patch.object(mark_abstention, "CASES_PATH", str(packet)),
            mock.patch.object(mark_abstention, "_runtime_config", return_value=self.config),
            mock.patch.object(
                mark_abstention, "_get", side_effect=AssertionError("dashboard used")
            ),
            mock.patch.object(
                mark_abstention,
                "_observed_stores",
                side_effect=AssertionError("private store used"),
            ),
            mock.patch("builtins.print") as printed,
        ):
            self.assertEqual(mark_abstention.main(["--freeze-codex", str(spec)]), 0)
        self.assertEqual(json.loads(packet.read_text())["v"], 6)
        text = str(printed.call_args_list)
        self.assertNotIn(str(self.path), text)
        self.assertNotIn("Please repair", text)

    def test_a_person_cannot_freeze_an_unsettled_or_resumed_turn(self) -> None:
        self.entry["captured_at"] = self.support.AT + 7
        with self.assertRaisesRegex(mark_abstention.FreezeError, "before-settled"):
            self.freeze()
        self.entry["captured_at"] = self.support.AT + 20
        with self.path.open("a") as f:
            f.write(json.dumps(self.support.event("task_started", 9, turn_id="turn-b")) + "\n")
        with self.assertRaisesRegex(mark_abstention.FreezeError, "lifecycle"):
            self.freeze()

    def test_a_person_cannot_vouch_a_child_still_writing_after_the_parent_stopped(self) -> None:
        child = self.support.rollout(self.root, sid=self.support.CHILD, parent=self.support.SID)
        self.entry["children"] = [str(child)]
        with child.open("a") as f:
            f.write(json.dumps(self.support.command(9, 1)) + "\n")
        with self.assertRaisesRegex(mark_abstention.FreezeError, "child-active"):
            self.freeze()

    def test_a_person_can_freeze_an_older_untagged_recorded_session(self) -> None:
        self.path = self.support.rollout(self.root, tagged=False)
        case = self.freeze()
        self.assertEqual(case["origin"], "recorded")
        self.assertEqual(self.reasons(case), [])
        self.assertTrue(any(fact["type"] == "user_message" for fact in case["producer_facts"]))

    def test_a_person_cannot_use_claude_stop_hook_fields_to_admit_codex(self) -> None:
        self.entry["row"]["finished_at"] = self.support.AT + 6
        with self.assertRaisesRegex(mark_abstention.FreezeError, "lifecycle"):
            self.freeze()

    def test_a_person_cannot_repoint_the_selection_to_a_different_native_path(self) -> None:
        case = self.freeze()
        duplicate = self.home / "other" / self.path.name
        duplicate.parent.mkdir()
        duplicate.write_bytes(self.path.read_bytes())
        reasons = mark_abstention.provenance(
            case,
            observations=(),
            ends=(),
            index={self.support.SID: str(duplicate)},
            config=self.config,
        )
        self.assertTrue(reasons)

    def test_a_person_can_revalidate_codex_without_opening_claude_stores(self) -> None:
        case = self.freeze()
        with (
            mock.patch.object(mark_abstention, "_runtime_config", return_value=self.config),
            mock.patch.object(
                mark_abstention, "_observed_stores", side_effect=AssertionError("store used")
            ),
            mock.patch.object(
                mark_abstention, "_transcript_index", side_effect=AssertionError("Claude scan used")
            ),
        ):
            vouch = mark_abstention.machine_vouch(str(self.home))
            self.assertEqual(vouch(case), [])
            self.assertEqual(vouch.lifecycle(case), "codex-transcript")

    def test_a_person_cannot_freeze_a_child_that_changes_between_sealing_and_copying(self) -> None:
        import contextlib  # noqa: PLC0415

        from compass_runtime import frozen_facts  # noqa: PLC0415

        child = self.support.rollout(self.root, sid=self.support.CHILD, parent=self.support.SID)
        self.entry["children"] = [str(child)]
        original = child.read_bytes()
        copy_sources = frozen_facts.frozen_codex_sources
        raced = False

        @contextlib.contextmanager
        def racing(*args: Any, **kwargs: Any) -> Any:
            nonlocal raced
            if not raced:
                raced = True
                child.write_bytes(original.replace(b"Please repair", b"Please ignore"))
                with copy_sources(*args, **kwargs) as result:
                    child.write_bytes(original)
                    yield result
            else:
                with copy_sources(*args, **kwargs) as result:
                    yield result

        with (
            mock.patch.object(frozen_facts, "frozen_codex_sources", side_effect=racing),
            self.assertRaisesRegex(mark_abstention.FreezeError, "source-moved"),
        ):
            self.freeze()

    def test_a_person_seals_the_exact_prompt_the_production_reader_selected(self) -> None:
        reading = mark_abstention._reading()
        produce = reading.produce
        prompts: list[str] = []

        def capture(*args: Any, **kwargs: Any) -> Any:
            sink = kwargs["model"]

            def observed(prompt: str, **options: Any) -> Any:
                prompts.append(prompt)
                return sink(prompt, **options)

            kwargs["model"] = observed
            return produce(*args, **kwargs)

        with mock.patch.object(reading, "produce", side_effect=capture):
            case = self.freeze()
        self.assertEqual(len(prompts), 2)
        self.assertEqual(
            mark_abstention.normalized_production_prompt(prompts[0]),
            mark_abstention.normalized_production_prompt(prompts[1]),
        )
        self.assertEqual(
            case["production_reading"]["prompt_digest"],
            mark_abstention.production_prompt_digest(prompts[0]),
        )
        self.assertIn("Please repair", prompts[0])
        self.assertNotIn("example is repaired", prompts[0])
        self.assertNotIn(str(self.path), prompts[0])

    def test_a_person_is_told_when_the_parser_has_changed(self) -> None:
        case = self.freeze()
        case["parser"] = "stale"
        self.assertEqual(self.reasons(case), ["frozen-on-another-parser"])

    def test_a_person_cannot_drop_a_failed_check_a_person_message_or_a_refusal(self) -> None:
        rows = [json.loads(line) for line in self.path.read_text().splitlines()]
        rows[3] = self.support.command(3, 1, "python3 -m unittest")
        rows.insert(
            3,
            self.support.message(
                "<codex_internal_context>hidden</codex_internal_context>", tagged=False, delta=2
            ),
        )
        self.support.write(self.path, rows)
        case = self.freeze()
        import copy  # noqa: PLC0415

        self.assertTrue(any(fact.get("result") == "failed" for fact in case["producer_facts"]))
        for kind in ("failed", "user_message", "message_refusals"):
            changed = copy.deepcopy(case)
            if kind == "message_refusals":
                changed[kind] = []
            else:
                changed["producer_facts"] = [
                    fact
                    for fact in changed["producer_facts"]
                    if fact.get("type") != kind and fact.get("result") != kind
                ]
            with self.subTest(kind=kind):
                self.assertEqual(self.reasons(changed), ["codex-frozen-content-differs"])

    def test_a_person_cannot_use_a_claude_case_in_the_new_codex_packet(self) -> None:
        case = self.freeze()
        case["harness"] = "claude"
        self.assertIn("only Codex", mark_abstention.packet_mismatch({"v": 6, "cases": [case]}))

    def test_a_person_sees_no_source_path_in_an_offline_refusal(self) -> None:
        self.entry["transcript"] = str(self.home / "PRIVATE-PATH-MARKER.jsonl")
        spec = self.home / "spec.json"
        spec.write_text(json.dumps({"cases": [self.entry]}))
        with (
            mock.patch.object(mark_abstention, "CASES_PATH", str(self.home / "packet/cases.json")),
            mock.patch.object(mark_abstention, "_runtime_config", return_value=self.config),
            mock.patch("builtins.print") as printed,
        ):
            self.assertEqual(mark_abstention.main(["--freeze-codex", str(spec)]), 1)
        self.assertNotIn("PRIVATE-PATH-MARKER", str(printed.call_args_list))
        self.assertFalse((self.home / "packet/cases.json").exists())

    def test_a_person_sees_no_spec_path_or_content_when_json_cannot_be_read(self) -> None:
        spec = self.home / "PRIVATE-SPEC-MARKER.json"
        spec.write_text("PRIVATE-CONTENT-MARKER not-json")
        with (
            mock.patch.object(mark_abstention, "CASES_PATH", str(self.home / "packet/cases.json")),
            mock.patch("builtins.print") as printed,
        ):
            self.assertEqual(mark_abstention.main(["--freeze-codex", str(spec)]), 1)
        self.assertNotIn("PRIVATE-SPEC-MARKER", str(printed.call_args_list))
        self.assertNotIn("PRIVATE-CONTENT-MARKER", str(printed.call_args_list))

    def test_a_person_cannot_admit_another_sessions_native_identity(self) -> None:
        self.entry["sid"] = self.support.CHILD
        with self.assertRaisesRegex(mark_abstention.FreezeError, "other-session"):
            self.freeze()

    def test_a_person_cannot_recover_words_after_an_unselected_prefix_field_changed(self) -> None:
        case = self.freeze()
        self.path.write_bytes(self.path.read_bytes().replace(b"0.167.0", b"0.167.1"))
        wanted = [
            row
            for row in mark_abstention.case_ledger({"v": 6}, case)
            if row["type"] == "user_message"
        ]
        lookup = mark_abstention.native_case_person_lookup(
            case, config=self.config, index={self.support.SID: str(self.path)}
        )
        assert lookup is not None
        with self.assertRaisesRegex(mark_abstention.FreezeError, "source"):
            lookup(wanted)

    def test_a_person_cannot_call_an_owner_selected_export_a_native_recording(self) -> None:
        copied = self.home / "exported" / self.path.name
        copied.parent.mkdir()
        copied.write_bytes(self.path.read_bytes())
        self.entry["sessions_root"] = str(copied.parent)
        self.entry["transcript"] = str(copied)
        with self.assertRaisesRegex(mark_abstention.FreezeError, "native-store"):
            self.freeze()

    def test_a_person_keeps_late_parent_results_and_settings_in_the_frozen_evidence(self) -> None:
        with self.path.open("a") as handle:
            handle.write(json.dumps(self.support.command(9, 1)) + "\n")
            handle.write(
                json.dumps({"type": "event_msg", "payload": {"type": "thread_settings_applied"}})
                + "\n"
            )
        case = self.freeze()
        self.assertEqual(self.reasons(case), [])
        self.assertTrue(any(fact.get("result") == "failed" for fact in case["producer_facts"]))
        self.assertEqual(case["row_snapshot"]["turn_end_at"], self.support.AT + 6)

    def test_a_person_cannot_keep_a_stop_after_unplaceable_work_metadata(self) -> None:
        with self.path.open("a") as handle:
            handle.write(
                json.dumps({"type": "event_msg", "payload": {"type": "unknown_work"}}) + "\n"
            )
        with self.assertRaisesRegex(mark_abstention.FreezeError, "lifecycle"):
            self.freeze()
