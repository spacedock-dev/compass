"""The repo-wide ISO-8601 rule: an offset-less stamp means UTC.

The rule only has teeth on a machine whose local time is not UTC: where it is,
a naive-means-local bug and a naive-means-UTC fix produce identical numbers, so
an assertion cannot tell them apart. That is why the original defect survived in
`parse_ts` and `quota._epoch` unnoticed, and it shapes this file into two layers.

Every assertion here states the contract directly, comparing against an
explicitly UTC-constructed instant. Those run everywhere, and they discriminate
on any developer machine that is not itself UTC, which is where the defect was
found.

On top of that, the tests marked with `needs_tz` **force** a non-UTC timezone, so
the discrimination does not depend on where the suite happens to run. That needs
`time.tzset`, which is Unix-only, so they skip on Windows rather than erroring:
the first version of this file called it unconditionally and took out the whole
`platform-tests` Windows job. The contract-level assertions still run there.
"""

from __future__ import annotations

import datetime as dt
import os
import random
import re
import shlex
import sys
import time
import unicodedata
import unittest
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, ClassVar, Final
from unittest import mock

from compass_runtime import (
    check_results,
    command_reads,
    harness_prompts,
    link_hosts,
    quota,
    records,
    value_scrub,
)
from compass_runtime.annotation_prompts import direction_review
from compass_runtime.redaction import headers, recognition, recognizers, rows, view
from compass_runtime.redaction import patterns as redaction_patterns
from compass_runtime.redaction import prose as redaction_prose
from compass_runtime.redaction import words as redaction_words

from . import steps
from .redaction_surfaces import render_text

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


# +08:00 with no DST, so the offset is the same in every season and a failure
# reads as a timezone bug rather than as a date-dependent flake. This is also
# the offset the defect was found on.
TZ = "Asia/Taipei"

# `time.tzset` exists on Unix only. Probed rather than keyed off `sys.platform`
# so the skip follows the capability the tests actually need.
HAS_TZSET = hasattr(time, "tzset")
needs_tz = unittest.skipUnless(
    HAS_TZSET, "time.tzset is Unix-only, so the process timezone cannot be forced here"
)


@contextmanager
def tz(name: str) -> Iterator[None]:
    """Run the body with `TZ` set, restoring both the variable and libc's cache.

    `time.tzset` is what actually moves `datetime.timestamp()`'s idea of local
    time; setting the environment variable alone changes nothing in a process
    that has already read it. Callers must carry `@needs_tz`.
    """
    before = os.environ.get("TZ")
    os.environ["TZ"] = name
    time.tzset()
    try:
        yield
    finally:
        if before is None:
            del os.environ["TZ"]
        else:
            os.environ["TZ"] = before
        time.tzset()


def public_redactors() -> dict[str, Callable[[str], str]]:
    return {
        "redact_secrets": rows.redact_secrets,
        "safe_text": lambda text: rows.safe_text(text, 100_000),
        "redact_clip": lambda text: rows.redact_clip(text, 100_000),
        "mask_prose": redaction_prose.mask_prose,
    }


def contextual_credential_cases() -> Iterator[tuple[str, str, str, str, str, str, bool]]:
    # Enumerates the contextual shape streams and the word masker branches. The
    # public shape redactors do not promise the command-only forms mask_prose does.
    value = "Synthetic" + "Context123456"
    contexts = {
        "cued assignment": ("DB_PASSWORD={}", True),
        "generic assignment": ("SESSION={}", False),
        "quoted assignment": ('DB_PASSWORD="{} with spaces"', True),
        "aws secret assignment": ("aws_secret_access_key=" + "{0}" * 2, True),
        "password flag": ("tool --password {}", True),
        "short password flag": ("tool -p {}", False),
        "joined password flag": ("tool -p{}", False),
        "auth flag": ("tool --auth {}", False),
        "cookie flag": ("curl --cookie {}", False),
        "joined cookie flag": ("curl --cookie={}", False),
        "npm auth flag": ("npm //host/:_authToken {}", False),
        "redis password": ("redis-cli -a {}", False),
        "redis joined password": ("redis-cli --pass={}", False),
        "ssh passphrase": ("ssh-keygen -N {}", False),
        "ldap password": ("ldapsearch -w {}", False),
        "ldap joined password": ("ldapsearch -w{}", False),
        "http user": ("curl -u user:{}", True),
        "http joined user": ("curl --user=user:{}", True),
        "http proxy user": ("curl --proxy-user user:{}", False),
        "httpie user": ("http -a user:{}", False),
        "url userinfo": ("https://user:{}@host/", True),
        "quoted userinfo": ("user:{}@host", False),
        "authorization header": ("Authorization: Bearer {}", True),
        "proxy authorization": ("Proxy-Authorization: Basic {}", True),
        "bare authorization": ("Authorization: {}", True),
        "encoded authorization": ("Authorization%3A%20Basic%20{}", True),
        "standalone scheme": ("Token {}", True),
        "bare bearer": ("Bearer {}", True),
        "api header": ("X-Api-Key: {}", False),
        "cookie header": ("curl -H Cookie: {}", False),
        "joined vendor header": ("curl --header=X-Vault-Token:{}", True),
        "extraheader": ("git -c http.extraheader=X-Api-Key:{}", False),
        "netrc login": ("machine host login user password {}", True),
        "netrc default": ("default password {}", True),
        "signed query": ("https://host/?X-Amz-Signature={}", True),
        "html signed query": ("https://host/?a=b&amp;sig={}", True),
        "json signed query": (r"https://host/?a=b\u0026sig={}", True),
        "secret string": ('SecretString: "{}"', True),
        "dotted config": ("tool -Dspring.datasource.password={}", True),
        "literal pair": ("kubectl --from-literal name={}", False),
        "vault login": ("vault login {}", False),
        "cargo login": ("cargo login {}", False),
        "aws configure": ("aws configure set aws_secret_access_key {}", False),
        "aws ssm": ("aws ssm put-parameter --value {}", False),
        "gh secret": ("gh secret set NAME --body {}", False),
    }
    contexts.update(
        {
            "quoted spaced userinfo": ('"user:{} with spaces@host"', False),
            "clustered curl user": ("curl -sSu user:{}", False),
            "wget joined user flag": ("wget --user=user:{}", False),
            "wget short joined user": ("wget -uuser:{}", False),
            "redis short joined password": ("redis-cli -a{}", False),
            "ssh joined passphrase": ("ssh-keygen -N{}", False),
            "wrapped authorization": ("Authorization:\nBasic {}", True),
            "wrapped api header": ("X-Api-Key:\n{}", False),
            "quoted netrc": ('machine host login user password "{} with spaces"', True),
            "openssl pass source": ("openssl -passin pass:{}", False),
        }
    )
    leads = {
        "aws": "AKIA" + "Q" * 16,
        "google": "AIza" + "R" * 35,
        "github": "ghp_" + "S" * 36,
        "slack": "xoxb-" + "T" * 24,
    }
    for name, (template, shared) in contexts.items():
        secret = value if name != "aws secret assignment" else "Q" * 20
        context = template.format(secret)
        for family, key in leads.items():
            for form, lead in (
                ("name", key + "_NAME=ordinary"),
                ("bare", key),
                ("session", key + "_SESSION=ordinary"),
            ):
                for cleaner in public_redactors():
                    command_contexts = {
                        "clustered curl user",
                        "wget joined user flag",
                        "wget short joined user",
                        "redis short joined password",
                        "ssh joined passphrase",
                        "redis password",
                        "ssh passphrase",
                        "ldap password",
                        "ldap joined password",
                        "http proxy user",
                        "httpie user",
                        "vault login",
                        "cargo login",
                        "aws configure",
                        "aws ssm",
                        "gh secret",
                    }
                    prose_admitted = name not in {"cookie header", "openssl pass source"} and (
                        name not in command_contexts or (form != "bare" and family != "slack")
                    )
                    protected = shared or (cleaner == "mask_prose" and prose_admitted)
                    yield name, family, form, cleaner, lead + " " + context, secret, protected


class IsoEpochTest(unittest.TestCase):
    # 2026-01-02T03:04:05Z, chosen so every field differs and a transposition
    # cannot pass by symmetry.
    UTC_EPOCH = dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.UTC).timestamp()

    @needs_tz
    def test_a_naive_stamp_is_read_as_utc_not_as_local(self) -> None:
        # The regression. Under +08:00 the old `fromisoformat().timestamp()`
        # returned this instant minus eight hours, which is what pushed a live
        # turn out of the activity window.
        with tz(TZ):
            self.assertEqual(self.UTC_EPOCH, records.iso_epoch("2026-01-02T03:04:05"))

    @needs_tz
    def test_the_naive_reading_does_not_move_with_the_timezone(self) -> None:
        readings = []
        for name in ("UTC", TZ, "America/New_York"):
            with tz(name):
                readings.append(records.iso_epoch("2026-01-02T03:04:05"))
        self.assertEqual([self.UTC_EPOCH] * 3, readings)

    @needs_tz
    def test_an_explicit_offset_is_honoured_rather_than_overridden(self) -> None:
        # The common case in practice: every source measured on 2026-08-06 sends
        # one. A fix that forced UTC onto an aware stamp would break these.
        with tz(TZ):
            self.assertEqual(self.UTC_EPOCH, records.iso_epoch("2026-01-02T03:04:05+00:00"))
            self.assertEqual(self.UTC_EPOCH, records.iso_epoch("2026-01-02T11:04:05+08:00"))
            self.assertEqual(self.UTC_EPOCH, records.iso_epoch("2026-01-01T22:04:05-05:00"))

    @needs_tz
    def test_a_trailing_z_is_accepted(self) -> None:
        with tz(TZ):
            self.assertEqual(self.UTC_EPOCH, records.iso_epoch("2026-01-02T03:04:05Z"))

    def test_unusable_input_is_nothing_rather_than_a_guess(self) -> None:
        unusable: tuple[object, ...] = (
            "",
            "not a date",
            "2026-13-45T99:99:99",
            None,
            1_700_000_000,
            [],
            {},
        )
        for value in unusable:
            self.assertIsNone(records.iso_epoch(value), repr(value))


class ContractTest(unittest.TestCase):
    """The rule stated without forcing a timezone, so Windows checks it too.

    These compare against an explicitly UTC-constructed instant, which is the
    contract itself rather than a proxy for it. They cannot fail on a machine
    whose local time is already UTC, and they catch the defect on every machine
    that is not, which includes the one it was found on. The `needs_tz` tests
    above remove that dependency where the platform allows it; these are what
    keeps the Windows runner from asserting nothing at all.
    """

    NAIVE = "2026-01-02T03:04:05"
    EXPECTED = dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.UTC).timestamp()

    def test_every_reader_agrees_a_naive_stamp_is_the_utc_instant(self) -> None:
        # One assertion per reader, because the whole defect was two of the four
        # disagreeing with the other two.
        self.assertEqual(self.EXPECTED, records.iso_epoch(self.NAIVE))
        self.assertEqual(self.EXPECTED, records.parse_ts(self.NAIVE))
        self.assertEqual(self.EXPECTED, records.parse_utc_sql(self.NAIVE.replace("T", " ")))
        self.assertEqual(self.EXPECTED, quota._epoch(self.NAIVE))

    def test_a_naive_stamp_and_its_utc_spelling_are_the_same_instant(self) -> None:
        # The rule as an equality between two inputs rather than against a
        # constant, so it holds whatever the machine's clock is set to.
        for aware in (self.NAIVE + "Z", self.NAIVE + "+00:00"):
            self.assertEqual(records.iso_epoch(aware), records.iso_epoch(self.NAIVE), aware)
            self.assertEqual(records.parse_ts(aware), records.parse_ts(self.NAIVE), aware)

    def test_an_offset_is_never_overridden(self) -> None:
        # Tz-independent by construction: +08:00 and -05:00 name the same instant
        # as the Z spelling, whatever the reader's own zone.
        self.assertEqual(
            records.iso_epoch("2026-01-02T03:04:05Z"),
            records.iso_epoch("2026-01-02T11:04:05+08:00"),
        )
        self.assertEqual(
            records.iso_epoch("2026-01-02T03:04:05Z"),
            records.iso_epoch("2026-01-01T22:04:05-05:00"),
        )


class ParseTsTest(unittest.TestCase):
    """`parse_ts` is the transcript reader: Claude, Pi, turns, transcripts."""

    @needs_tz
    def test_a_naive_transcript_stamp_is_utc(self) -> None:
        with tz(TZ):
            self.assertEqual(
                dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.UTC).timestamp(),
                records.parse_ts("2026-01-02T03:04:05"),
            )

    @needs_tz
    def test_it_agrees_with_the_shared_helper(self) -> None:
        # Both readers must not drift again, which is how they came to disagree.
        with tz(TZ):
            for value in ("2026-01-02T03:04:05", "2026-01-02T03:04:05Z", "bad"):
                self.assertEqual(records.iso_epoch(value), records.parse_ts(value), value)


class UsageSignalTest(unittest.TestCase):
    @staticmethod
    def _record(value: object) -> dict[str, object]:
        return {
            "type": "assistant",
            "message": {"usage": {"output_tokens": value}},
        }

    def test_claude_output_tokens_are_the_only_measured_signal(self) -> None:
        self.assertEqual(37, records.usage_signal(self._record(37), "claude"))
        self.assertEqual(0, records.usage_signal(self._record(0), "claude"))

    def test_a_claude_shaped_record_is_refused_for_every_other_scanned_harness(self) -> None:
        record = self._record(37)
        for harness in ("codex", "copilot", "gemini", "droid"):
            with self.subTest(harness=harness):
                self.assertIsNone(records.usage_signal(record, harness))

    def test_malformed_or_unmeasured_values_are_nothing_not_zero(self) -> None:
        malformed: tuple[object, ...] = (None, True, -1, 1.5, "37", {}, [])
        for value in malformed:
            with self.subTest(value=value):
                self.assertIsNone(records.usage_signal(self._record(value), "claude"))
        self.assertIsNone(
            records.usage_signal(
                {"type": "user", "message": {"usage": {"output_tokens": 37}}},
                "claude",
            )
        )
        self.assertIsNone(records.usage_signal({"type": "assistant"}, "claude"))


class ParseUtcSqlTest(unittest.TestCase):
    """`parse_utc_sql` reads Copilot's and Goose's SQLite text columns."""

    @needs_tz
    def test_sqlites_space_separated_default_spelling_is_read_as_utc(self) -> None:
        with tz(TZ):
            self.assertEqual(
                dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.UTC).timestamp(),
                records.parse_utc_sql("2026-01-02 03:04:05"),
            )

    @needs_tz
    def test_an_offset_bearing_column_is_honoured(self) -> None:
        # Copilot's real store was measured sending these, so the naive branch is
        # a guard rather than the normal path.
        with tz(TZ):
            self.assertEqual(
                dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.UTC).timestamp(),
                records.parse_utc_sql("2026-01-02 11:04:05+08:00"),
            )

    def test_unusable_input_is_zero_because_the_callers_window_on_it(self) -> None:
        for value in (None, "", "nonsense", 0):
            self.assertEqual(0, records.parse_utc_sql(value), repr(value))


class QuotaEpochTest(unittest.TestCase):
    """`quota._epoch` reads `resets_at`, which drives every reset countdown."""

    @needs_tz
    def test_a_naive_reset_stamp_is_utc(self) -> None:
        # An eight-hour error here moves the countdown and, since A5, the burn
        # projection that fires off `resetAt`.
        with tz(TZ):
            self.assertEqual(
                dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.UTC).timestamp(),
                quota._epoch("2026-01-02T03:04:05"),
            )

    @needs_tz
    def test_an_offset_bearing_reset_stamp_is_honoured(self) -> None:
        with tz(TZ):
            self.assertEqual(
                dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.UTC).timestamp(),
                quota._epoch("2026-01-02T03:04:05+00:00"),
            )

    @needs_tz
    def test_a_numeric_stamp_still_passes_through_unchanged(self) -> None:
        # The endpoint has sent both shapes; epoch seconds carry no timezone
        # question and must not be routed through the ISO reader.
        with tz(TZ):
            self.assertEqual(1_700_000_000.0, quota._epoch(1_700_000_000))
            self.assertIsNone(quota._epoch(0))
            self.assertIsNone(quota._epoch(True))


class StripPromptWrappersTest(unittest.TestCase):
    """The image marker is an envelope around a prompt, not a prompt.

    Both spellings were measured in the wild: Codex writes an XML-ish
    `<image …>` and Claude writes `[Image: source: …]` in plain text.
    """

    def test_a_codex_image_wrapper_yields_the_text_behind_it(self) -> None:
        # All 36 Codex records that open with one carried operator text after
        # it, so this is the case that rejecting on the tag would have lost.
        text = (
            '<image name=[Image #1] path="/var/folders/tmp/Screenshot.png"> </image> '
            "Where are you seeing this?"
        )

        self.assertEqual("Where are you seeing this?", harness_prompts.strip_prompt_wrappers(text))

    def test_an_unquoted_attribute_with_spaces_and_hashes_does_not_stop_it(self) -> None:
        # Codex spells the name `[Image #1]` with no quotes at all, so an
        # attribute matcher that expected quoting would leave the tag in place.
        self.assertEqual(
            "ok", harness_prompts.strip_prompt_wrappers("<image name=[Image #1]> </image> ok")
        )

    def test_several_attachments_are_all_peeled(self) -> None:
        # One message can carry several screenshots, each its own marker.
        codex = '<image path="/a.png"></image><image path="/b.png"></image>look at both'
        claude = "[Image: source: /a.png] [Image: source: /b.png] look at both"

        self.assertEqual("look at both", harness_prompts.strip_prompt_wrappers(codex))
        self.assertEqual("look at both", harness_prompts.strip_prompt_wrappers(claude))

    def test_the_no_colon_spelling_is_peeled_too(self) -> None:
        # One record in 386 spells it this way, which is why the separator is a
        # character class rather than a literal colon.
        self.assertEqual("go", harness_prompts.strip_prompt_wrappers("[Image source: /a.png] go"))

    def test_a_marker_only_message_strips_to_nothing(self) -> None:
        # 385 of 386 Claude `[Image:` records are exactly this.
        self.assertEqual("", harness_prompts.strip_prompt_wrappers("[Image: source: /a.png]"))

    def test_ordinary_text_is_returned_unchanged_apart_from_trimming(self) -> None:
        self.assertEqual(
            "Fix the flaky test", harness_prompts.strip_prompt_wrappers("  Fix the flaky test  ")
        )


class InjectedPromptTest(unittest.TestCase):
    """Which user records are the harness talking, rather than the operator.

    Every shape asserted here was counted in a local corpus: 2,737 Codex
    user-role texts across 457 rollouts, and 21,899 Claude user-role texts
    across 3,769 transcripts.
    """

    def test_every_measured_codex_tag_is_rejected(self) -> None:
        for tag in sorted(harness_prompts._CODEX_USER_TAGS | harness_prompts._CODEX_DEVELOPER_TAGS):
            with self.subTest(tag=tag):
                self.assertTrue(harness_prompts.injected_prompt(f"<{tag}>body</{tag}>", "codex"))

    def test_every_measured_claude_tag_is_rejected(self) -> None:
        for tag in sorted(harness_prompts._CLAUDE_USER_TAGS):
            with self.subTest(tag=tag):
                self.assertTrue(harness_prompts.injected_prompt(f"<{tag}>body</{tag}>", "claude"))

    def test_the_measured_vocabulary_is_pinned_literally(self) -> None:
        """The two tests above iterate the very sets they assert against, so
        they stay green for any contents: delete the corpus's largest injection
        shape and nothing fails. These figures are the vocabulary itself, so a
        tag that goes missing or an unmeasured one that creeps in is caught.
        """
        self.assertEqual(12, len(harness_prompts._CODEX_USER_TAGS))
        self.assertEqual(7, len(harness_prompts._CODEX_DEVELOPER_TAGS))
        self.assertEqual(9, len(harness_prompts._CLAUDE_USER_TAGS))
        self.assertEqual(
            {
                "bash-input",
                "bash-stdout",
                "local-command-stdout",
                "task-notification",
                "teammate-message",
            },
            (harness_prompts._CODEX_USER_TAGS | harness_prompts._CODEX_DEVELOPER_TAGS)
            & harness_prompts._CLAUDE_USER_TAGS,
        )
        for tag in (
            "recommended_plugins",
            "skill",
            "subagent_notification",
            "user_shell_command",
            "codex_internal_context",
        ):
            self.assertIn(tag, harness_prompts._CODEX_USER_TAGS)
        for tag in ("permissions", "multi_agent_mode", "collaboration_mode"):
            self.assertIn(tag, harness_prompts._CODEX_DEVELOPER_TAGS)
        for tag in ("local-command-caveat", "system-reminder", "local-command-stderr"):
            self.assertIn(tag, harness_prompts._CLAUDE_USER_TAGS)
        # The slash-command wrappers are absent on purpose; see the test below.
        for tag in ("command-message", "command-name", "command-args"):
            self.assertNotIn(tag, harness_prompts._ANY_INJECTED_TAG)

    def test_a_slash_command_is_the_operator_speaking(self) -> None:
        """A slash command is what the person asked for, in harness markup.

        Rejecting it cost 1,493 of 15,109 `_turn_signal`-reachable Claude
        prompts, and `prompt_words.prompt_title` renders these same bytes as
        `/review 1287`, so the predicate agreeing with it is the contract.
        """
        text = (
            "<command-message>review is running…</command-message>\n"
            "<command-name>/review</command-name>\n"
            "<command-args>1287</command-args>"
        )
        for harness in ("codex", "claude", "droid"):
            with self.subTest(harness=harness):
                self.assertFalse(harness_prompts.injected_prompt(text, harness))

    def test_a_teammate_message_is_still_not_the_operator(self) -> None:
        # The measured cost is accepted, not overlooked: 563 local sessions
        # carry one and will show nothing from it.
        self.assertTrue(
            harness_prompts.injected_prompt("<teammate-message>go</teammate-message>", "claude")
        )

    def test_an_attribute_bearing_tag_is_still_recognised(self) -> None:
        # The commonest injection of all carries attributes, so a matcher that
        # only understood `<name>` would miss 1,176 Claude records.
        self.assertTrue(
            harness_prompts.injected_prompt(
                '<teammate-message teammate_id="lead">go</teammate-message>', "claude"
            )
        )

    def test_the_two_harness_vocabularies_do_not_transfer(self) -> None:
        """Codex underscores and Claude hyphens are different sets, and only
        five names are in both. Treating one list as universal would reject
        operator text on the harness that never sends that shape."""
        self.assertTrue(harness_prompts.injected_prompt("<recommended_plugins>x", "codex"))
        self.assertFalse(harness_prompts.injected_prompt("<recommended_plugins>x", "claude"))
        self.assertTrue(harness_prompts.injected_prompt("<local-command-caveat>x", "claude"))
        self.assertFalse(harness_prompts.injected_prompt("<local-command-caveat>x", "codex"))

    def test_an_unmeasured_harness_gets_the_union(self) -> None:
        # No evidence to narrow with, and every name in either set is machinery
        # no operator opens a prompt with.
        for tag in ("recommended_plugins", "local-command-caveat"):
            with self.subTest(tag=tag):
                self.assertTrue(harness_prompts.injected_prompt(f"<{tag}>x", "droid"))

    def test_an_image_wrapper_is_stripped_rather_than_rejected(self) -> None:
        text = '<image name=[Image #1] path="/tmp/a.png"></image> Where are you seeing this?'

        self.assertFalse(harness_prompts.injected_prompt(text, "codex"))

    def test_a_wrapper_around_an_injection_is_still_rejected(self) -> None:
        # Stripping happens first, so what the envelope carries is what decides.
        self.assertTrue(
            harness_prompts.injected_prompt(
                "[Image: source: /a.png] Stop hook feedback: retry", "claude"
            )
        )

    def test_nothing_left_after_stripping_is_a_rejection(self) -> None:
        for empty in ("", "   ", "[Image: source: /a.png]", "<image></image>"):
            with self.subTest(text=empty):
                self.assertTrue(harness_prompts.injected_prompt(empty, "claude"))

    def test_every_untagged_prefix_is_rejected_on_both_harnesses(self) -> None:
        """No tag regex can reach these: the harness writes them as prose."""
        for prefix in harness_prompts._INJECTED_PROMPT_PREFIXES:
            for harness in ("codex", "claude"):
                with self.subTest(prefix=prefix, harness=harness):
                    self.assertTrue(
                        harness_prompts.injected_prompt(prefix + " and then some", harness)
                    )

    def test_warmup_is_matched_whole_not_as_a_prefix(self) -> None:
        # All 97 occurrences are exactly this word. As a prefix it would reject
        # a person asking for a warmup, which is a person saying something.
        self.assertTrue(harness_prompts.injected_prompt("Warmup", "claude"))
        self.assertFalse(
            harness_prompts.injected_prompt("Warmup the cache before the run", "claude")
        )

    def test_a_leading_invisible_character_does_not_defeat_every_branch(self) -> None:
        """The one degenerate class that failed OPEN.

        ``str.strip()`` removes whitespace and none of these is whitespace to
        Python, so a single one in front of a record defeated the leading-tag
        regex, the prose prefixes and the whole-body set at once — all three
        branches — and `injected_prompt` answered "the operator said this" about
        the harness's own machinery. `safe_text` strips most of the same set, but
        it runs after this on every path that reads a prompt.

        Falsifying edit: drop `_PROMPT_TRIM_RE` from `strip_prompt_wrappers`.
        """
        for name, lead in (
            ("BOM", "\ufeff"),
            ("zero-width space", "\u200b"),
            ("word joiner", "\u2060"),
            ("LRM", "\u200e"),
            ("RLO", "\u202e"),
            ("two of them", "\ufeff\u2060"),
            ("one either side of a space", "\ufeff \u2060"),
        ):
            for body in (
                "<local-command-caveat>x",
                "Stop hook feedback: retry",
                "Warmup",
            ):
                with self.subTest(lead=name, body=body):
                    self.assertTrue(harness_prompts.injected_prompt(lead + body, "claude"))
        # And the other direction: the trim must not turn a real prompt into an
        # injection, which it would if it ate anything visible.
        self.assertFalse(
            harness_prompts.injected_prompt("\ufeffFix the flaky Windows test", "claude")
        )

    def test_operator_text_survives(self) -> None:
        for text in (
            "Fix the flaky Windows test",
            "commit and push the changes",
            "1",
            # Markup that is not at the front is not an envelope.
            "Replace the <div> wrapper in the header",
            # An unlisted tag is somebody pasting markup, not the harness.
            "<RecceActionProvider> renders twice, find out why",
        ):
            with self.subTest(text=text):
                self.assertFalse(harness_prompts.injected_prompt(text, "claude"))


class InstructionLineTest(unittest.TestCase):
    """The line-2 primitives: what counts as a continuation, and what publishes."""

    def test_a_short_acknowledgement_is_a_continuation_and_a_short_order_is_not(self) -> None:
        # The whole reason this is a word count rather than a character count.
        # "create a pr" is 11 characters and states work; "yes, go ahead and do
        # that" is 27 and states none. A character threshold picks the wrong one
        # of those two, which is how a "<40 chars" rule came to replace 402 good
        # lines to fix 81 bad ones.
        for text in ("proceed", "continue", "yes, do that", "1 and 2", "sure, proceed"):
            with self.subTest(text=text):
                self.assertTrue(harness_prompts.bare_continuation(text))
        for text in (
            "resolve the blocker and create the pr",
            "Fix the flaky Windows test and report what moved",
        ):
            with self.subTest(text=text):
                self.assertFalse(harness_prompts.bare_continuation(text))

    def test_a_reading_with_no_label_is_never_published(self) -> None:
        # The label is what makes a second-hand or stale line survivable, so an
        # unlabelled one is not a degraded reading — it is a claim the runtime
        # cannot support, and there is no branch that may emit one.
        self.assertIsNone(harness_prompts.instruction_line("", "real text", 100.0))
        self.assertIsNone(harness_prompts.instruction_line("agent", "", 100.0))
        self.assertIsNone(harness_prompts.instruction_line("agent", None, 100.0))
        self.assertIsNone(harness_prompts.instruction_line("agent", "   ", 100.0))

    def test_the_text_is_bounded_and_scrubbed_like_every_other_vendor_string(self) -> None:
        # `last_prompt` beside it is published raw at the collector; this field
        # is not, and the difference is deliberate. The value is untrusted
        # transcript text on its way to the DOM.
        hostile = "drop\u202ethe bidi\x07 override " + "x" * 400
        line = harness_prompts.instruction_line("earlier", hostile, 12.0)

        assert line is not None
        # Cap plus one, not the cap: the ellipsis `clip` appends sits one past
        # the width it cut to, and scrubbing at the cap takes it back off. This
        # is the bound, not the rendered width \u2014 every real caller hands this
        # already-clipped text, so one character of headroom is what keeps the
        # truncation marked. See the docstring, and line 1's identical `+ 1`.
        self.assertEqual(harness_prompts.INSTRUCTION_CAP_CHARS + 1, len(line["text"]))
        self.assertNotIn("\u202e", line["text"])
        self.assertNotIn("\x07", line["text"])
        self.assertEqual("earlier", line["label"])
        self.assertEqual(12.0, line["at"])

    def test_a_clipped_line_keeps_the_ellipsis_that_marks_it_clipped(self) -> None:
        # 29 of 1,906 published Claude lines ended in an unmarked mid-token cut,
        # because `clip` appends `\u2026` AFTER cutting to the cap and the scrub then
        # trimmed exactly that character off. A cut with no marker reads as the
        # operator having written a truncated sentence.
        clipped = "x" * harness_prompts.INSTRUCTION_CAP_CHARS + "\u2026"
        line = harness_prompts.instruction_line("asked", clipped, 12.0)

        assert line is not None
        self.assertTrue(line["text"].endswith("\u2026"), line["text"][-20:])

    def test_an_unusable_stamp_is_published_as_zero_rather_than_as_now(self) -> None:
        # The page renders an age from this. A missing stamp read as the current
        # time would label a two-hour-old line "earlier, 0s", which is the one
        # reading the label exists to prevent.
        for stamp in (None, 0, -5.0):
            with self.subTest(stamp=stamp):
                line = harness_prompts.instruction_line("agent", "text", stamp)
                assert line is not None
                self.assertEqual(0, line["at"])


class RedactSecretsTest(unittest.TestCase):
    """Credential shapes on their way to the DOM.

    Every value below is synthetic and deliberately obvious: a documented
    placeholder, or a real prefix followed by a run of one letter. Nothing in
    this repository — test, fixture, capture or commit message — may carry a
    value that would work, which is the whole reason the shape list was measured
    by counting rather than by reading.
    """

    # (name, a fake of that shape, what the operator should be shown instead)
    FAKES = (
        ("anthropic api key", "sk-ant-api03-" + "A" * 95, "sk-ant-…REDACTED"),
        ("anthropic oauth token", "sk-ant-oat01-" + "B" * 95, "sk-ant-…REDACTED"),
        ("openai key", "sk-" + "C" * 48, "sk-…REDACTED"),
        ("stripe secret key", "sk_live_" + "U" * 24, "sk_live_…REDACTED"),
        ("stripe restricted key", "rk_test_" + "U" * 24, "rk_test_…REDACTED"),
        # The documented AWS placeholder, and its session-credential sibling.
        ("aws access key", "AKIAIOSFODNN7EXAMPLE", "AKIA…REDACTED"),
        ("aws session key", "ASIAIOSFODNN7EXAMPLE", "ASIA…REDACTED"),
        ("github pat", "ghp_" + "D" * 36, "ghp_…REDACTED"),
        ("github oauth", "gho_" + "E" * 36, "gho_…REDACTED"),
        ("github fine-grained pat", "github_pat_" + "V" * 60, "github_pat_…REDACTED"),
        ("gitlab pat", "glpat-" + "W" * 20, "glpat-…REDACTED"),
        ("npm token", "npm_" + "X" * 36, "npm_…REDACTED"),
        ("linear api key", "lin_api_" + "Z" * 40, "lin_api_…REDACTED"),
        # The cued shape. What names the kind is the key name in front of the
        # value, so that is what survives instead of a fixed count of leading
        # characters, and `AKIA…REDACTED` stops implying the pair is covered.
        (
            "aws secret access key",
            "aws_secret_access_key = " + "Q" * 40,
            "aws_secret_access_key = …REDACTED",
        ),
        ("slack bot token", "xoxb-" + "0" * 12 + "-" + "0" * 12 + "-" + "F" * 24, "xoxb-…REDACTED"),
        ("slack app token", "xapp-1-" + "Y" * 20, "xapp-…REDACTED"),
        ("posthog key", "phc_" + "G" * 43, "phc_…REDACTED"),
        ("google api key", "AIza" + "H" * 35, "AIza…REDACTED"),
        ("gcloud access token", "ya29." + "FAKEFAKEFAKE" * 4, "ya29.…REDACTED"),
        (
            "secrets manager value",
            '"SecretString": "FakePass99"',
            '"SecretString": "…REDACTED"',
        ),
        (
            "netrc password",
            "machine example.com login bob password FakePass99",
            "machine example.com login bob password …REDACTED",
        ),
        (
            "pre-signed url signature",
            "https://b.example.com/k?X-Amz-Signature=abcdef0123456789",
            "https://b.example.com/k?X-Amz-Signature=…REDACTED",
        ),
        ("jwt", "eyJ" + "I" * 20 + "." + "J" * 20 + "." + "K" * 20, "eyJ…REDACTED"),
        (
            "pem private key",
            "-----BEGIN RSA PRIVATE KEY-----\n" + "L" * 64 + "\n-----END RSA PRIVATE KEY-----",
            "-----BEGIN …REDACTED",
        ),
        (
            "connection string",
            "postgres://someone:NOTAREALPASSWORD@db.example:5432/app",
            "postgres://…REDACTED@db.example:5432/app",
        ),
        # The `cued` shape: no shape of its own, so the cue in front names it and
        # stays, and only the value goes (review, 2026-10-03).
        ("bearer value", "Authorization: Bearer placeholder123", "Authorization: Bearer …REDACTED"),
        ("cued flag value", "--password placeholder123", "--password …REDACTED"),
        ("standalone scheme", "Basic ZmFrZTpmYWtlOTk=", "Basic …REDACTED"),
        ("schemeless header", "Authorization: MadeUpToken99", "Authorization: …REDACTED"),
        (
            "encoded header",
            "Authorization%3A%20Basic%20YTpi",
            "Authorization%3A%20Basic%20…REDACTED",
        ),
        ("langfuse secret", "sk-lf-00000000-1111-2222-3333-444444444444", "sk-lf-…REDACTED"),
        ("langfuse public", "pk-lf-abcdef01-2345-6789-abcd-ef0123456789", "pk-lf-…REDACTED"),
    )

    # Every cue the `cued` shape reads, each with a synthetic value, and the forms it
    # leaves alone: code that assigns, prose that merely names a cue, and a short word.
    CUED = (
        ("password=placeholder1", "password=…REDACTED"),
        ('Password="placeholder1"', 'Password="…REDACTED"'),
        ("passwd=placeholder1", "passwd=…REDACTED"),
        ("pwd=placeholder1", "pwd=…REDACTED"),
        ("secret=placeholder1", "secret=…REDACTED"),
        ("token=placeholder1", "token=…REDACTED"),
        ("api_key=placeholder1", "api_key=…REDACTED"),
        ("APIKEY=placeholder1", "APIKEY=…REDACTED"),
        ("DB_PASSWORD=placeholder1 make run", "DB_PASSWORD=…REDACTED make run"),
        ("GH_TOKEN=placeholder1", "GH_TOKEN=…REDACTED"),
        ("APP_SECRET=placeholder1", "APP_SECRET=…REDACTED"),
        ("STRIPE_KEY=placeholder1", "STRIPE_KEY=…REDACTED"),
        # The names the final review found the first spelling missed (2026-10-03).
        ("MY_DB_PASSWORD=placeholder1", "MY_DB_PASSWORD=…REDACTED"),
        ("GITHUB_API_TOKEN=placeholder1", "GITHUB_API_TOKEN=…REDACTED"),
        ("OPENAI_API_KEY=placeholder1", "OPENAI_API_KEY=…REDACTED"),
        ("AWS_SESSION_TOKEN=placeholder1", "AWS_SESSION_TOKEN=…REDACTED"),
        ("PGPASSWORD=placeholder1", "PGPASSWORD=…REDACTED"),
        ("db_password=placeholder1", "db_password=…REDACTED"),
        ("my_api_key=placeholder1", "my_api_key=…REDACTED"),
        ('{"password": "place holder1"}', '{"password": "…REDACTED"}'),
        ("password: placeholder1", "password: …REDACTED"),
        ("--password placeholder1", "--password …REDACTED"),
        ("--token=placeholder1", "--token=…REDACTED"),
        ("DB_PASSWORD = placeholder1", "DB_PASSWORD = …REDACTED"),
        ("DB_PASSWORD='place holder 1'", "DB_PASSWORD='…REDACTED'"),
        ("password=placeholder", "password=…REDACTED"),
        # Bearer: after `Authorization:` anything, otherwise a credential-like value.
        ("Authorization: Bearer abc", "Authorization: Bearer …REDACTED"),
        ("bearer placeholder1placeholder2", "bearer …REDACTED"),
    )
    CUED_LEFT_ALONE = (
        "token = next_token()",
        "the tokens are fine",
        "sort_key=name",
        "the bearer of it",
        "http://127.0.0.1:4553",
        # Prose and code that names a value rather than holding one.
        "Add bearer auth to the API client",
        "bearer placeholder1",
        "secret=staging",
        "token=$NEXT",
        "TOKEN=${GH_TOKEN}",
        "password = None",
        "api_key = os.environ",
        "secret = self.secret",
        "Monkey: banana",
        "primary key: id",
        "secret: the plan",
        "PWD=/home/someone/repo",
    )

    def test_a_cued_value_with_no_shape_is_masked_and_its_cue_kept(self) -> None:
        for fake, expected in self.CUED:
            with self.subTest(fake=fake):
                self.assertEqual(expected, rows.redact_secrets(fake))
        for text in self.CUED_LEFT_ALONE:
            with self.subTest(text=text):
                self.assertEqual(text, rows.redact_secrets(text))

    def test_a_person_keeps_ordinary_words_after_case_variants_of_secret_assignments(self) -> None:
        for ascii_name, variant in (
            ("secret", "\u017fecret"),
            ("CLIENT_SECRET", "CLIENT_\u017fECRET"),
            ("token", "to\u212aen"),
        ):
            for name in (ascii_name, variant):
                for value, shown in (("staging", "staging"), ("madeup99", "…REDACTED")):
                    with self.subTest(name=name, value=value):
                        raw = f"{name}={value}"
                        expected = f"{name}={shown}"
                        self.assertEqual(expected, rows.redact_secrets(raw))
                        self.assertEqual(expected, rows.safe_text(raw, 4000))

    def test_a_person_keeps_assignment_values_out_of_model_prose_across_spellings(self) -> None:
        for name in (
            "secret",
            "\u017fecret",
            "CLIENT_SECRET",
            "CLIENT_\u017fECRET",
            "token",
            "to\u212aen",
            "DISK",
            "D\u0130SK",
            "D\u0131SK",
        ):
            for value in ("staging", "MadeUpExample", '"two words"'):
                with self.subTest(name=name, value=value):
                    raw = f"Review {name}={value} now"
                    self.assertEqual(
                        f"Review {name}=…REDACTED now", redaction_prose.mask_prose(raw)
                    )
                    if value.isalpha():
                        self.assertEqual(raw, rows.safe_text(raw, 4000))

    def test_a_person_keeps_formatted_long_s_assignments_private_in_model_prose(self) -> None:
        for template in (
            "Review (\u017fecret={})",
            "Review CLIENT_\u017fECRET = {}",
            "Review \u017fec<wbr>ret={}",
            "Review \u017fec<!-- -->ret = {}",
        ):
            with self.subTest(template=template):
                raw = template.format("staging")
                visible = template.replace("<wbr>", "").replace("<!-- -->", "")
                self.assertEqual(visible.format("…REDACTED"), redaction_prose.mask_prose(raw))
                self.assertEqual(raw, rows.safe_text(raw, 4000))

    def test_a_person_can_share_case_variants_of_credential_cues_without_the_values(self) -> None:
        for cue in ("pa\u017fsword=", "bEaReR ", "ap\u0131key=", "?s\u0130g=", "To\u212aen "):
            with self.subTest(cue=cue):
                self.assertEqual(
                    f"{cue}…REDACTED", rows.redact_secrets(f"{cue}MadeUpExampleValue99")
                )

    def test_every_measured_shape_is_replaced_by_a_visible_marker(self) -> None:
        for name, fake, expected in self.FAKES:
            with self.subTest(shape=name):
                self.assertEqual(expected, rows.redact_secrets(fake))

    def test_the_words_around_a_credential_survive_it(self) -> None:
        # Dropping the line would lose the instruction, which is the useful part
        # and the whole reason the card carries one.
        line = f"rotate {'ghp_' + 'M' * 36} then push the branch"
        self.assertEqual("rotate ghp_…REDACTED then push the branch", rows.redact_secrets(line))

    def test_the_marker_is_visible_rather_than_silent(self) -> None:
        # An operator who cannot see that something was removed never learns
        # their prompt history holds a live key, and so never rotates it.
        self.assertIn("REDACTED", rows.redact_secrets("AIza" + "N" * 35))

    def test_two_credentials_on_one_line_are_both_replaced(self) -> None:
        line = f"{'sk-ant-api03-' + 'P' * 90} and {'ghp_' + 'Q' * 36}"
        redacted = rows.redact_secrets(line)
        self.assertEqual("sk-ant-…REDACTED and ghp_…REDACTED", redacted)

    def test_what_the_filter_must_leave_alone(self) -> None:
        # Each of these is a thing that really appears in a prompt and really
        # looks like a secret to a careless rule. A blanked instruction line is
        # the cost of getting one of them wrong.
        for name, text in (
            ("git sha", "revert e83c5163316f89bfbde7d9ab23ca2e25604af290 and rerun"),
            ("uuid", "session 9f3c1a55-0000-4000-8000-000000000000 is stuck"),
            ("base64 in a diff", "+ QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVphYmNkZWZnaGlq=="),
            ("long path", "/Users/x/repos/p/compass/skills/compass/compass_runtime/records.py"),
            ("prose with gh", "check the highlight tonight and the light in the right place"),
            ("hyphenated token", "dask-scheduler-configuration-defaults-file-name"),
            ("plain url", "see https://github.com/spacedock-dev/marketplace/pull/223"),
            ("scp remote", "git@github.com:spacedock-dev/marketplace.git"),
            ("ssh url", "ssh://git@github.com/spacedock-dev/marketplace.git"),
            # The dashboard's own address. A port reads as `host:number` and the
            # `@` test lets it through the gate, so this is the false positive
            # that would have blanked the most instruction lines in this repo.
            ("dashboard url", "open http://127.0.0.1:4553/api/data?all=1"),
            ("url with a user and no password", "clone https://someone@github.com/o/r.git"),
            ("image tag", "docker run postgres:16 with the seed applied"),
            ("hex blob", "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"),
            ("iso stamp", "2026-08-27T07:15:44.002Z"),
        ):
            with self.subTest(name=name):
                self.assertEqual(text, rows.redact_secrets(text))

    def test_a_credential_shaped_body_inside_a_longer_token_is_redacted(self) -> None:
        inside = "not_a_sk-" + "R" * 40
        self.assertEqual("not_a_sk-…REDACTED", rows.redact_secrets(inside))
        hyphenated = "not-a-sk-" + "R" * 40
        self.assertEqual(hyphenated, rows.redact_secrets(hyphenated))

    def test_an_unambiguous_key_is_redacted_whatever_precedes_it(self) -> None:
        # Each body qualifies on its own, including the shortest Anthropic body.
        for lead in ("x", "1", "_", "-"):
            for name, fake in (
                ("anthropic", "sk-ant-api03-" + "A" * 100),
                ("aws", "AKIAIOSFODNN7EXAMPLE"),
                ("github fine-grained", "github_pat_" + "C" * 40),
            ):
                with self.subTest(shape=name, lead=lead):
                    redacted = rows.redact_secrets(lead + fake)
                    self.assertIn("REDACTED", redacted)
                    self.assertLess(len(redacted), len(lead + fake))
        short = "x" + "sk-ant-" + "B" * 20
        self.assertEqual("xsk-ant-…REDACTED", rows.redact_secrets(short))

    def test_touching_credentials_hide_both_bodies_when_a_match_caps_inside_the_next_prefix(
        self,
    ) -> None:
        for length in range(251, 256):
            for second_prefix, second_body in (("ghp_", "B" * 36), ("github_pat_", "C" * 40)):
                raw = "rotate " + "ghp_" + "A" * length + second_prefix + second_body + " today"
                for clean in (
                    rows.redact_secrets,
                    lambda text: rows.safe_text(text, 10_000),
                    lambda text: rows.redact_clip(text, 10_000),
                    redaction_prose.mask_prose,
                ):
                    with self.subTest(length=length, second=second_prefix, clean=clean):
                        shown = clean(raw)
                        expected = "rotate ghp_…REDACTED today"
                        if length == 255:
                            expected = "rotate ghp_…REDACTED" + second_prefix + "…REDACTED today"
                        self.assertEqual(expected, shown)

    def test_aws_and_google_keys_are_hidden_before_a_token_character_suffix(self) -> None:
        for prefix, body in (("AKIA", "Q" * 16), ("ASIA", "R" * 16), ("AIza", "S" * 35)):
            for lead in ("", " ", "x", "1", "_", "=", "(", "-"):
                for suffix in ("_prod", "-prod", "a", "7"):
                    raw = lead + prefix + body + suffix
                    for clean in (
                        rows.redact_secrets,
                        lambda text: rows.safe_text(text, 10_000),
                        lambda text: rows.redact_clip(text, 10_000),
                        redaction_prose.mask_prose,
                    ):
                        with self.subTest(prefix=prefix, lead=lead, suffix=suffix, clean=clean):
                            expected = lead + prefix + "…REDACTED" + suffix
                            if clean is redaction_prose.mask_prose:
                                expected = expected.strip()
                            self.assertEqual(expected, clean(raw))

    def test_a_split_uppercase_assignment_keeps_its_value_private_after_a_hidden_boundary(
        self,
    ) -> None:
        value = "Synthetic" + "Value123"
        for hidden in ("\u200b", "<wbr>", "<!-- gap -->", '<span title="<">', "<!-- <!-- x -->"):
            for prefix in ("AKIA", "ASIA"):
                raw = "word" + hidden + prefix + "Q" * 16 + "_K" + hidden + "EY=" + value
                for clean in (
                    rows.redact_secrets,
                    lambda text: rows.safe_text(text, 10_000),
                    lambda text: rows.redact_clip(text, 10_000),
                ):
                    with self.subTest(hidden=hidden, prefix=prefix, clean=clean):
                        self.assertNotIn(value, clean(raw))

    def test_a_key_shaped_assignment_name_keeps_its_assigned_value_private(self) -> None:
        value = "Synthetic" + "Value123"
        for prefix, body, suffixes in (
            ("AKIA", "Q" * 16, ("_KEY", "_PASSWORD", "_TOKEN")),
            ("ASIA", "R" * 16, ("_KEY", "_PASSWORD", "_TOKEN")),
            ("AIza", "S" * 35, ("_PASSWORD", "_TOKEN")),
        ):
            for suffix in suffixes:
                for clean in (
                    rows.redact_secrets,
                    lambda text: rows.safe_text(text, 10_000),
                    lambda text: rows.redact_clip(text, 10_000),
                    redaction_prose.mask_prose,
                ):
                    with self.subTest(prefix=prefix, suffix=suffix, clean=clean):
                        shown = clean(prefix + body + suffix + "=" + value)
                        self.assertNotIn(value, shown)
                        self.assertIn("REDACTED", shown)

    def test_prose_values_sharing_the_marker_text_are_withheld_whole(self) -> None:
        for value in ("Synthetic" + "REDACTED", "Synthetic" + "ED", "…" + "Synthetic123"):
            for template, expected in (
                ("SESSION={}", "SESSION=…REDACTED"),
                ("tool -p {}", "tool -p …REDACTED"),
                ("user:{}@host", "user:…REDACTED@host"),
            ):
                with self.subTest(value=value, template=template):
                    self.assertEqual(expected, redaction_prose.mask_prose(template.format(value)))

    def test_quoted_assignments_preserve_later_command_secret_masking(self) -> None:
        value = "Synthetic" + "Command123"
        commands = (
            "redis-cli -a {}",
            "ssh-keygen -N {}",
            "ldapsearch -w {}",
            "vault login {}",
            "cargo login {}",
            "aws configure set aws_secret_access_key {}",
            "gh secret set NAME --body {}",
        )
        leads = (
            "DB_PASSWORD='synthetic setup value' ",
            'DB_PASSWORD="synthetic setup value" ',
            "X='user:synthetic setup value@host' ",
        )
        for lead in leads:
            for command in commands:
                with self.subTest(lead=lead, command=command):
                    self.assertNotIn(
                        value, redaction_prose.mask_prose(lead + command.format(value))
                    )

    def test_a_quoted_assignment_across_lines_keeps_later_command_secrets_private(self) -> None:
        value = "Synthetic" + "Command123"
        for separator in ("\n", "\r", "\r\n", "\v", "\f", "\x85", "\u2028", "\u2029"):
            for quote in ("'", '"'):
                with self.subTest(separator=repr(separator), quote=quote):
                    text = "X=" + quote + "user:synthetic" + separator + "setup value@host" + quote
                    self.assertNotIn(
                        value, redaction_prose.mask_prose(text + " redis-cli -a " + value)
                    )

    def test_an_unclosed_userinfo_assignment_keeps_later_command_secrets_private(self) -> None:
        value = "Synthetic" + "Command123"
        for separator in (" ", "\n", "\r\n"):
            for quote, ending in (("'", ""), ('"', ""), ("'", '"'), ('"', "'")):
                with self.subTest(separator=repr(separator), quote=quote, ending=ending):
                    text = "X=" + quote + "user:ordinary" + separator + "setup@host" + ending
                    self.assertNotIn(
                        value, redaction_prose.mask_prose(text + " redis-cli -a " + value)
                    )

    def test_the_generated_slice_keeps_previously_hidden_context_values_private(self) -> None:
        # 12 prefixes x 16 contexts x 2 suffixes = 384 texts, each through four
        # public redactors. Admission recorded from main, independently of these
        # recognizers: all paths, prose words, or a discovered command only.
        value = "Synthetic" + "ContextSecret123456"
        prefixes = (
            ("", True),
            ("SESSION=ordinary ", True),
            ("DB_PASSWORD='synthetic setup value' ", True),
            ('DB_PASSWORD="synthetic setup value" ', True),
            ("X='user:synthetic setup value@host' ", True),
            ("X='user:synthetic\nsetup value@host' ", True),
            ("X='user:synthetic setup value@host ", True),
            ("env DB_PASSWORD='synthetic setup value' ", True),
            ('sudo -u synthetic DB_PASSWORD="synthetic setup value" ', True),
            ("printf ordinary | ", False),
            ("ordinary\n", False),
            ("( ", False),
        )
        contexts = (
            ("redis-cli -a {}", "command"),
            ("ssh-keygen -N {}", "command"),
            ("ldapsearch -w {}", "command"),
            ("vault login {}", "command"),
            ("cargo login {}", "command"),
            ("aws configure set aws_secret_access_key {}", "command"),
            ("gh secret set NAME --body {}", "command"),
            ("curl -u user:{}", "all"),
            ("https://user:{}@host/path", "all"),
            ("Authorization: Bearer {}", "all"),
            ("machine host login user password {}", "all"),
            ("https://host/?sig={}", "all"),
            ("SESSION={}", "prose"),
            ('SecretString: "{}"', "all"),
            ("tool -Dspring.datasource.password={}", "all"),
            ("tool --password {}", "all"),
        )
        for lead, command_seen in prefixes:
            for template, admission in contexts:
                for suffix in ("", "\nordinary"):
                    text = lead + template.format(value) + suffix
                    for name, cleaner in public_redactors().items():
                        shown = cleaner(text)
                        if admission == "all" or (
                            name == "mask_prose" and (admission == "prose" or command_seen)
                        ):
                            with self.subTest(
                                lead=lead, template=template, suffix=suffix, path=name
                            ):
                                self.assertNotIn(value, shown)

    def test_incomplete_assignment_quotes_never_publish_their_values(self) -> None:
        value = "Synthetic" + "Command123"
        for opening in ("'", '"', "'''", '""'):
            with self.subTest(opening=opening):
                self.assertNotIn(value, redaction_prose.mask_prose("X=" + opening + value))
                self.assertNotIn(
                    value,
                    redaction_prose.mask_prose("X=" + opening + " ssh-keygen -N" + value),
                )
        self.assertNotIn(
            value,
            redaction_prose.mask_prose("X='user:ordinary setup@host'\" ssh-keygen -N " + value),
        )

    def test_redacted_userinfo_does_not_hide_the_later_commands_identity(self) -> None:
        value = "Synthetic" + "Command123"
        text = "sudo _X=https://user:ordinary\x00setup@host\x1dcurl --proxy-user user:" + value
        self.assertNotIn(value, redaction_prose.mask_prose(text))

    def test_an_inner_redaction_keeps_the_enclosing_quoted_assignment_private(self) -> None:
        value = "Synthetic" + "Command123"
        text = "DB_PASSWORD=\"Authorization:\x00Bearer\x00OrdinarySetup123'\x1c"
        text += "curl --proxy-user user:" + value + '"'
        for name, cleaner in public_redactors().items():
            with self.subTest(path=name):
                self.assertNotIn(value, cleaner(text))

    def test_derived_command_discovery_preserves_original_assignment_names(self) -> None:
        value = "Synthetic" + "Command123"
        for name in ("AKIA" + "Q" * 16 + "_X", "AIza" + "R" * 35 + "_X"):
            for setup in (
                "https://user:ordinary\x1dsetup@host ",
                "'Authorization:\x00Bearer\x00OrdinarySetup123\"\x1c",
            ):
                with self.subTest(name=name, setup=setup):
                    text = "command " + name + "=" + setup + "gh secret set NAME --body " + value
                    self.assertNotIn(value, redaction_prose.mask_prose(text))

    def test_controls_in_a_setup_value_do_not_consume_the_later_command(self) -> None:
        value = "Synthetic" + "Command123"
        text = "rtk proxy DB_PASSWORD=Authorization:\x00Bearer\x00OrdinarySetup123\tredis-cli -a "
        self.assertNotIn(value, redaction_prose.mask_prose(text + value + "'"))

    def test_a_masked_header_keeps_its_later_userinfo_and_continued_value_private(self) -> None:
        value = "Synthetic" + "Command123"
        for text in ("'Authorization:p3' n " + value + "@", "Authorization:\x003\u2028" + value):
            with self.subTest(text=text):
                self.assertNotIn(value, redaction_prose.mask_prose(text))

    def test_control_normalization_retains_later_userinfo_recognition(self) -> None:
        value = "Synthetic" + "Command123"
        for name in ("X", "AIza" + "R" * 35 + "_X"):
            with self.subTest(name=name):
                text = "( " + name + "='Authorization:p3'\tssh-keygen -N " + value + "@host"
                self.assertNotIn(value, redaction_prose.mask_prose(text))

    def test_contextual_credentials_stay_private_after_key_shaped_leads(self) -> None:
        for name, family, form, cleaner, text, value, protected in contextual_credential_cases():
            with self.subTest(context=name, family=family, form=form, cleaner=cleaner):
                shown = public_redactors()[cleaner](text)
                if protected:
                    self.assertNotIn(value, shown)
                self.assertIn("REDACTED", shown)

    def test_key_shaped_assignment_names_preserve_mask_prose_value_masking(self) -> None:
        value = "Synthetic" + "Session123"
        for prefix, body in (("AKIA", "Q" * 16), ("ASIA", "R" * 16), ("AIza", "S" * 35)):
            for suffix in ("_SESSION", "_CONFIG", "_CREDENTIAL", "_prod"):
                with self.subTest(prefix=prefix, suffix=suffix):
                    shown = redaction_prose.mask_prose(prefix + body + suffix + "=" + value)
                    self.assertNotIn(value, shown)
                    self.assertNotIn(body, shown)
                    self.assertIn("REDACTED", shown)

    def test_colliding_openers_cannot_hide_the_next_credential_body(self) -> None:
        slack_body = "Synthetic" + "Slack12345"
        google_body = "Synthetic" + "Google" + "Q" * 20
        for first, collision, body in (
            ("ghp_" + "A" * 250, "xoxoxb-", slack_body),
            ("ghp_" + "A" * 249, "xoxapp-", slack_body),
            ("sk-" + "A" * 174, "AKIAIza", google_body),
        ):
            for clean in (
                rows.redact_secrets,
                lambda text: rows.safe_text(text, 10_000),
                lambda text: rows.redact_clip(text, 10_000),
                redaction_prose.mask_prose,
            ):
                with self.subTest(collision=collision, clean=clean):
                    shown = clean(first + collision + body)
                    self.assertNotIn(body, shown)
                    self.assertNotIn("A" * 32, shown)

    def test_url_passwords_crossing_a_capped_value_stay_private(self) -> None:
        password = "Synthetic" + "Url123"
        for cue, lengths in (
            ("TOKEN=", (400, 505, 506, 512)),
            ("default password ", (400, 505, 506, 512)),
            ("?sig=", (2000, 2041, 2042, 2048)),
        ):
            for length in lengths:
                for clean in (
                    rows.redact_secrets,
                    lambda text: rows.safe_text(text, 10_000),
                    lambda text: rows.redact_clip(text, 10_000),
                    redaction_prose.mask_prose,
                ):
                    with self.subTest(cue=cue, length=length, clean=clean):
                        raw = cue + "A" * length + "https://alice:" + password + "@example.com"
                        shown = clean(raw)
                        self.assertNotIn(password, shown)
                        self.assertIn("REDACTED", shown)

    def test_an_aws_secret_after_a_capped_github_token_stays_private(self) -> None:
        body = "Q" * 40
        raw = "github_pat_" + "A" * 75 + "aws_secret_access_key=" + body
        for clean in (
            rows.redact_secrets,
            lambda text: rows.safe_text(text, 10_000),
            lambda text: rows.redact_clip(text, 10_000),
            redaction_prose.mask_prose,
        ):
            with self.subTest(clean=clean):
                self.assertNotIn(body, clean(raw))

    def test_merging_an_enclosing_assignment_hides_the_key_in_its_name_too(self) -> None:
        value = "Synthetic" + "Value123"
        for prefix, body in (("AKIA", "Q" * 16), ("ASIA", "R" * 16), ("AIza", "S" * 35)):
            for formatting in ("", "<wbr>" * 20, "\u200b" * 20):
                raw = "SERVICE_" + formatting + prefix + body + "_TOKEN=" + value
                for clean in (
                    rows.redact_secrets,
                    lambda text: rows.safe_text(text, 10_000),
                    lambda text: rows.redact_clip(text, 10_000),
                    redaction_prose.mask_prose,
                ):
                    with self.subTest(prefix=prefix, formatting=formatting, clean=clean):
                        shown = clean(raw)
                        self.assertNotIn(body, shown)
                        self.assertNotIn(value, shown)
                        self.assertTrue(shown.startswith("SERVICE_"))

    def test_a_second_assignment_crossing_the_first_value_cap_stays_private(self) -> None:
        value = "Synthetic" + "Value123"
        raw = "TOKEN=" + "A" * 505 + "/PASSWORD=" + value
        for clean in (
            rows.redact_secrets,
            lambda text: rows.safe_text(text, 10_000),
            lambda text: rows.redact_clip(text, 10_000),
            redaction_prose.mask_prose,
        ):
            with self.subTest(clean=clean):
                self.assertNotIn(value, clean(raw))

    def test_a_rejected_span_does_not_shield_a_later_credential(self) -> None:
        # A rejected identifier must not stop the scan before a later credential.
        line = "dask-scheduler-configuration-defaults-file-name then AKIAIOSFODNN7EXAMPLE"
        redacted = rows.redact_secrets(line)
        self.assertIn("AKIA…REDACTED", redacted)
        self.assertNotIn("EXAMPLE", redacted)
        self.assertIn("dask-scheduler-configuration-defaults-file-name", redacted)

    def test_rejected_outer_identifier_is_rescanned_for_a_nested_credential(self) -> None:
        lead = "dask-" + "word-" * 35 + "ab-"
        fake_body = "A" * 95
        raw = lead + "sk-ant-api03-" + fake_body
        outer = redaction_patterns._SECRET_RE.search(raw)
        self.assertIsNotNone(outer)
        assert outer is not None
        nested = raw.index("sk-ant-")
        self.assertLess(outer.start(), nested)
        self.assertLess(nested, outer.end())
        self.assertIsNone(headers._mark_secret(outer))
        for clean in (
            rows.redact_secrets,
            lambda text: rows.safe_text(text, 10_000),
            lambda text: rows.redact_clip(text, 10_000),
            redaction_prose.mask_prose,
        ):
            with self.subTest(clean=clean):
                result = clean(raw)
                self.assertNotIn(fake_body, result)
                self.assertEqual(lead + "sk-ant-…REDACTED", result)

    def test_a_url_credential_with_no_username_is_redacted(self) -> None:
        # `redis://:password@host` is the form Redis documents, and the username
        # half required a character, so every one of these published the whole
        # password. NOTAREALPASSWORD is the fixture the connection-string fake
        # above uses.
        for scheme in ("redis", "rediss", "postgres", "postgresql", "mysql", "mongodb", "amqp"):
            with self.subTest(scheme=scheme):
                line = f"connect {scheme}://:NOTAREALPASSWORD@db.example:6379/0"
                redacted = rows.redact_secrets(line)
                self.assertNotIn("NOTAREALPASSWORD", redacted)
                self.assertEqual(
                    f"connect {scheme}://…REDACTED@db.example:6379/0",
                    redacted,
                )

    def test_a_url_credential_clipped_before_the_at_sign_is_redacted(self) -> None:
        # A title is cut at 80 characters and `last_prompt` at 140, and the cut
        # can land between the password and the `@` the shape was anchored on.
        # Two corpus records sit at the title cap. Every clip that keeps any of
        # the password must still be marked.
        line = "redis://someone:NOTAREALPASSWORD@db.example:6379/0"
        for clip in range(line.index(":", 8) + 2, line.index("@") + 2):
            with self.subTest(clip=clip):
                redacted = rows.redact_secrets(line[:clip])
                self.assertIn("REDACTED", redacted)
                self.assertNotIn("NOTAREALPASSWORD"[: clip - 16], redacted)

    def test_a_host_and_port_at_the_end_of_a_line_is_left_alone(self) -> None:
        # The guard on the clipped-`@` arm. Without it every address ending in a
        # port reads as a credential, and the dashboard's own URL is in prompts
        # here constantly. The `@` puts each of these on the slow path, so the
        # pattern is doing the work rather than the gate.
        for name, text in (
            ("dashboard url at the end", "mail me@example.com then open http://127.0.0.1:4553"),
            ("https with a port", "ping ops@example.com about https://example.com:8443"),
            ("scheme, port and a path", "me@x.io said http://127.0.0.1:4553/api/data?all=1"),
            ("ssh url", "ssh://git@github.com/o/r.git beside http://127.0.0.1:4553"),
        ):
            with self.subTest(name=name):
                self.assertEqual(text, rows.redact_secrets(text))

    def test_a_line_break_inside_a_key_leaves_its_tail_beside_the_marker(self) -> None:
        # The residual, pinned rather than described. A line break through the
        # middle of a key defeats the match on the whole key, and `safe_text`
        # turns it into a space: the head still matches on its own and redacts,
        # and the tail behind it is a run with no prefix to match on. Both
        # SECURITY.md and the design doc used to say the match was defeated and
        # stop there, which reads as "nothing is published". An invisible control
        # no longer does this (`HiddenCharactersInsideACredentialTest`); a line
        # break is a real separator the shapes are tuned to, so it still does.
        for brk in ("\n", "\r", "\u2028"):
            with self.subTest(brk=repr(brk)):
                split = "sk-ant-api03-" + "A" * 40 + brk + "B" * 75
                published = rows.safe_text(f"rotate {split} now", 400)
                self.assertIn("sk-ant-…REDACTED", published)
                self.assertEqual(75, published.count("B"))
                self.assertNotIn("A" * 4, published, "the head in front of the break redacts")

    def test_a_body_longer_than_the_format_issues_stops_at_the_cap(self) -> None:
        # Greedy hyphen-inclusive bodies over-reached: a key glued to the words
        # behind it took the words with it, 85 characters matched with 71 of
        # them instruction. The cap is the vendor's own longest key, so what a
        # run past it can cost is bounded.
        run = "sk-ant-oat01-" + "A" * 40 + "-then" * 40
        redacted = rows.redact_secrets(run)
        self.assertIn("sk-ant-…REDACTED", redacted)
        # `sk-ant-` plus the 110-character cap is the most one match can eat, so
        # everything past it stands. Without the cap the whole run was one match.
        survivors = redacted[len("sk-ant-…REDACTED") :]
        self.assertGreaterEqual(len(survivors), len(run) - 117)
        self.assertTrue(survivors.endswith("-then"))

    def test_a_key_of_each_vendors_documented_length_is_fully_redacted(self) -> None:
        # The other half of the cap: it may not fall short of a real key, or the
        # tail past it publishes. One synthetic key per shape at the longest
        # length that vendor issues, asserted to leave no body behind.
        for name, fake in (
            ("anthropic", "sk-ant-api03-" + "A" * 95),
            ("openai project", "sk-proj-" + "C" * 156),
            ("openrouter", "sk-or-v1-" + "c" * 64),
            ("stripe", "sk_live_" + "U" * 99),
            ("github classic", "ghp_" + "D" * 36),
            ("github fine-grained", "github_pat_" + "V" * 82),
            ("gitlab", "glpat-" + "W" * 50),
            ("slack app", "xapp-1-A" + "0" * 10 + "-" + "1" * 13 + "-" + "F" * 64),
            ("posthog", "phc_" + "G" * 43),
            ("linear", "lin_api_" + "Z" * 40),
        ):
            with self.subTest(shape=name):
                redacted = rows.redact_secrets(f"rotate {fake} today")
                self.assertTrue(redacted.startswith("rotate "))
                self.assertTrue(
                    redacted.endswith("\u2026REDACTED today"),
                    "characters of the key survived past the cap",
                )

    def test_the_marker_is_never_published_half_written(self) -> None:
        # Measured on `last_prompt`: a key starting at lead 124 to 131 published
        # a marker with its tail cut off, and one at 132 or beyond published the
        # kept prefix and no marker at all — a row ending in `sk-ant-`, which
        # reads as a truncated key rather than a redacted one. No key body was
        # published at any lead, so this is about what the operator can believe.
        key = "sk-ant-api03-" + "Z" * 95
        for lead in range(110, 141):
            with self.subTest(lead=lead):
                published = rows.safe_text("x" * lead + " " + key, 140)
                self.assertNotIn("Z", published)
                self.assertTrue(
                    published.endswith("sk-ant-…REDACTED"),
                    "the marker is cut in half or missing entirely",
                )

    def test_a_pem_body_does_not_survive_the_control_character_scrub(self) -> None:
        # `safe_text` substitutes a space for every line break BEFORE the filter
        # runs, so a body class holding `\r\n` and not a space could not match
        # one character of a body on the path that publishes it: the header
        # redacted and the whole key went out behind it.
        body = "\n".join(["L" * 64] * 6)
        pem = f"-----BEGIN RSA PRIVATE KEY-----\n{body}\n-----END RSA PRIVATE KEY-----"
        published = rows.safe_text(pem, 600)
        self.assertEqual("-----BEGIN …REDACTED", published)

    def test_an_indented_pem_body_does_not_survive_either(self) -> None:
        # The separator, not the body class. A block pasted inside a fenced
        # example or a YAML value keeps its indent once the line break becomes a
        # space, and at an indent of 4 the run chain broke after the header: 6
        # body lines and 468 characters published behind the marker. Probed at
        # the indents either side of where it used to break.
        for indent in (0, 1, 3, 4, 8, 20):
            with self.subTest(indent=indent):
                pad = " " * indent
                body = "\n".join([pad + "L" * 64] * 6)
                pem = (
                    f"{pad}-----BEGIN RSA PRIVATE KEY-----\n{body}\n"
                    f"{pad}-----END RSA PRIVATE KEY-----"
                )
                published = rows.safe_text(pem, 600)
                self.assertNotIn("L" * 16, published)
                self.assertIn("…REDACTED", published)

    def test_a_header_with_no_key_behind_it_costs_no_sentence(self) -> None:
        # The reason the body is base64 runs rather than a class holding the
        # space: all 1,058 local PEM occurrences are a header naming the format
        # with prose behind it. A PEM line is 64 characters and a word is not.
        line = "-----BEGIN RSA PRIVATE KEY----- appears in the documentation for it"
        self.assertEqual(
            "-----BEGIN …REDACTED appears in the documentation for it",
            rows.redact_secrets(line),
        )

    def test_readers_can_follow_the_tutorial_between_two_key_delimiters(self) -> None:
        begin = "-" * 5 + "BEGIN RSA PRIVATE KEY" + "-" * 5
        instructions = "marks the start of the file. The last line is"
        line = "Look for " + begin + " " + instructions + " " + begin.replace("BEGIN", "END")
        self.assertTrue(instructions in rows.redact_secrets(line))

    def test_a_bare_forty_character_run_is_not_an_aws_secret(self) -> None:
        # The cue is what makes the shape decidable. Without it a git SHA, a
        # base64 chunk of a diff and a path segment all read as a secret key,
        # and the filter would blank an instruction line on every one.
        for name, text in (
            ("base64 blob", "paste " + "Q" * 40 + " into the form"),
            ("a nearby but unrelated word", "the secret is " + "Q" * 40),
            ("a cue with no value behind it", "set aws_secret_access_key from the vault"),
        ):
            with self.subTest(name=name):
                self.assertEqual(text, rows.redact_secrets(text))

    def test_a_credential_is_redacted_before_the_line_is_bounded(self) -> None:
        # Bounding first would publish the head of the key: a hundred characters
        # of it fit inside the cap, and the tail that fell off is what stops the
        # shape matching afterwards.
        line = "x" * 100 + " " + "sk-ant-api03-" + "S" * 95
        # What bounding first would have published: the cap falls inside the key.
        self.assertIn("S" * 20, line[: harness_prompts.LAST_PROMPT_CAP_CHARS])

        bounded = rows.safe_text(line, harness_prompts.LAST_PROMPT_CAP_CHARS)
        self.assertIn("sk-ant-…REDACTED", bounded)
        self.assertNotIn("S", bounded)
        self.assertLessEqual(len(bounded), harness_prompts.LAST_PROMPT_CAP_CHARS)

    def test_the_instruction_line_carries_no_credential(self) -> None:
        # The surface PR #223 added, and the one that widened the exposure.
        line = harness_prompts.instruction_line(
            "asked", "deploy with " + "sk-ant-oat01-" + "T" * 95, 12.0
        )
        assert line is not None
        self.assertEqual("deploy with sk-ant-…REDACTED", line["text"])

    def test_the_gate_reaches_every_shape_on_the_list(self) -> None:
        # The literal gate is an optimization, and an optimization in front of a
        # security filter is a way to ship a measured shape switched off. Each
        # alternative gets a fake here, so a shape added without a hint fails.
        listed = {name for name, _, _, _ in redaction_patterns._SECRET_SHAPES}
        covered = set()
        for _name, fake, expected in self.FAKES:
            match = redaction_patterns._SECRET_RE.search(fake)
            assert match is not None
            covered.add(match.lastgroup)
            with self.subTest(shape=match.lastgroup):
                self.assertEqual(expected, rows.redact_secrets(fake))
        self.assertEqual(listed, covered)


def _key(hidden: str = "") -> str:
    """A synthetic Anthropic-shaped key, with `hidden` struck through the middle of its body."""
    return "sk-ant-api03-" + "A" * 40 + hidden + "A" * 55


class KeyAssignmentAdmissionTest(unittest.TestCase):
    def test_key_assignment_values_stay_private_in_every_letter_case(self) -> None:
        value = "Synthetic" + "Assignment123"
        for stem in ("STRIPE", "Stripe", "stripe", "Team_Service", "cache_api"):
            for suffix in ("KEY", "KEy", "KeY", "Key", "kEY", "kEy", "keY", "key"):
                name = stem + "_" + suffix
                text = name + "=" + value
                for surface, clean in public_redactors().items():
                    with self.subTest(name=name, surface=surface):
                        self.assertEqual(name + "=…REDACTED", clean(text))

    def test_formatting_inside_a_key_assignment_name_never_exposes_its_value(self) -> None:
        value = "Synthetic" + "Assignment123"
        for name in ("STRIPE_KEY", "Stripe_Key", "stripe_key", "service_kEy"):
            for split in range(1, len(name)):
                for hidden in ("\u200b", "\u200c", "\u2060", "\x00", "<wbr>"):
                    text = name[:split] + hidden + name[split:] + "=" + value
                    for surface, clean in public_redactors().items():
                        with self.subTest(name=name, split=split, hidden=hidden, surface=surface):
                            self.assertNotIn(value, clean(text))
                            self.assertIn("…REDACTED", clean(text))

    def test_structural_keys_remain_readable_on_surfaces_that_mask_credentials(self) -> None:
        for name in (
            "sort_key",
            "primary_key",
            "foreign_key",
            "cache_key",
            "partition_key",
            "hotkey",
            "monkey",
            "team_sort_key",
            "table_primary_key",
            "Sort_Key",
            "TEAM_CACHE_Key",
            "cache_api_key_count",
            "key",
            "keyboard",
        ):
            text = name + "=column123"
            for surface, clean in public_redactors().items():
                with self.subTest(name=name, surface=surface):
                    if surface == "mask_prose":
                        self.assertNotIn("column123", clean(text))
                    else:
                        self.assertEqual(text, clean(text))

    def test_formatting_does_not_turn_a_structural_key_into_a_credential_cue(self) -> None:
        for name in (
            "sort_key",
            "primary_key",
            "foreign_key",
            "cache_key",
            "partition_key",
            "team_sort_key",
        ):
            for split in range(1, len(name)):
                for hidden in (
                    "\u200b",
                    "\u200c",
                    "\u2060",
                    "\x00",
                    "<wbr>",
                    "<!-- gap -->",
                    '<span title="<">',
                    "<!-- <!-- x -->",
                ):
                    text = name[:split] + hidden + name[split:] + "=column123"
                    for surface, clean in public_redactors().items():
                        with self.subTest(name=name, split=split, hidden=hidden, surface=surface):
                            if surface == "mask_prose":
                                continue
                            self.assertIn("column123", clean(text))
                            self.assertNotIn("…REDACTED", clean(text))

    def test_control_normalization_keeps_ordinary_key_cues_exempt_in_prose(self) -> None:
        for name in (
            "s\x00ort_key",
            "sort\x00_key",
            "primary\x01_key",
            "s\x00o<wbr>rt_key",
            "s\x00o\u200crt_key",
            "s\x00ort_k<wbr>ey",
            "s\x00ort_k\u200cey",
            "s\x00ort_key\x00",
            "s\x00ort_key<wbr>",
            "s\x00ort_key\u200c",
        ):
            for template in ("{} = column123", "{}: column123", '"{}": "column123"'):
                for before, after in (("", ""), ("password=hello ", ""), ("", " password=hello")):
                    text = before + template.format(name) + after
                    for surface, clean in public_redactors().items():
                        with self.subTest(
                            name=name,
                            template=template,
                            before=before,
                            after=after,
                            surface=surface,
                        ):
                            self.assertIn("column123", clean(text))

    def test_a_control_before_an_uppercase_key_keeps_its_word_boundary(self) -> None:
        self.assertEqual("s ORT_KEY=…REDACTED", rows.safe_text("s\x00ORT_KEY=column123", 1000))

    def test_formatting_inside_an_ordinary_key_keeps_its_own_credentials_private(self) -> None:
        value = "Synthetic" + "Credential123"
        for markup in ("<!-- {} -->", '<span title="{}">'):
            for credential in ("password\x00=" + value, "--password\x00" + value):
                text = "s" + markup.format(credential) + "ort_k<wbr>ey: column123"
                with self.subTest(markup=markup, credential=credential):
                    self.assertNotIn(value, rows.safe_text(text, 1000))
                    self.assertNotIn(value, redaction_prose.mask_prose(text))

    def test_oversized_markup_with_controls_stays_fully_masked(self) -> None:
        text = "\x00" + "<a " * 5462 + "sort_key: column123"
        self.assertEqual([], rows._ordinary_key_name_spans(text))
        self.assertEqual("…REDACTED", redaction_prose.mask_prose(text))

    def test_a_long_invisible_run_keeps_an_ordinary_key_readable(self) -> None:
        for hidden in ("\u200b", "\u200c"):
            text = "so" + hidden * 20_000 + "rt_key=column123"
            for surface, clean in public_redactors().items():
                if surface != "mask_prose":
                    with self.subTest(hidden=hidden, surface=surface):
                        shown = clean(text)
                        self.assertTrue("column123" in shown)
                        self.assertNotIn("…REDACTED", shown)

    def test_uppercase_structural_keys_keep_their_existing_protection(self) -> None:
        for name in (
            "SORT_KEY",
            "PRIMARY_KEY",
            "FOREIGN_KEY",
            "CACHE_KEY",
            "PARTITION_KEY",
            "sort<wbr>_KEY",
        ):
            for surface, clean in public_redactors().items():
                with self.subTest(name=name, surface=surface):
                    self.assertEqual(name + "=…REDACTED", clean(name + "=column123"))

    def test_key_cues_keep_code_references_and_short_values_readable(self) -> None:
        for name in ("Stripe_Key", "stripe_key", "service_kEy"):
            for value in ("None", "$VALUE", "os.environ", "next_key()", "ab"):
                text = name + "=" + value
                for surface, clean in public_redactors().items():
                    if surface != "mask_prose":
                        with self.subTest(name=name, value=value, surface=surface):
                            self.assertEqual(text, clean(text))


class HiddenCharactersInsideACredentialTest(unittest.TestCase):
    """Credentials an invisible character or an inert HTML construct was struck through.

    Each of these renders as nothing, so a key carrying one reads as a key and copies as one, while
    the shape filter saw two runs, or a cue word it did not know. The filter reads a second view
    with them removed and masks the matched span in the original, so the same characters in
    ordinary prose are left exactly where they were.
    """

    # The characters the audit named, plus the ones `safe_text` turns into spaces, which on that path
    # used to leave the tail of a key beside the marker.
    HIDDEN: ClassVar[tuple[str, ...]] = (
        "\u2060",  # word joiner
        "\ufeff",  # byte-order mark
        "\xad",  # soft hyphen
        "\u200c",  # zero-width non-joiner
        "\u200d",  # zero-width joiner
        "\u034f",  # combining grapheme joiner
        "\u180e",  # Mongolian vowel separator
        "\ufe0f",  # variation selector 16
        "\U000e0100",  # variation selector 17
        "\U000e0041",  # tag latin capital A
        "\x85",  # C1: next line
        "\x9b",  # C1: control sequence introducer
        "\x01",  # C0
        "\x1b",  # C0: escape
        "\x7f",  # DEL
        "\u061c",  # Arabic letter mark
        "\u200b",  # zero-width space
        "\u202e",  # right-to-left override
        "\u2066",  # left-to-right isolate
        "\u2060\u200d\ufe0f",  # several at once
    )
    MARKUP: ClassVar[tuple[str, ...]] = (
        "<wbr>",
        "<wbr/>",
        "<WBR >",
        "<!-- -->",
        "<!---->",
        # Longer than the 256 the issue suggested as a bound, which would have been a bypass.
        "<!--" + "note " * 80 + "-->",
        "<!-- a <b>tag</b> inside -->",
    )

    def assert_masked(self, text: str, survivor: str) -> None:
        for name, published in (
            ("redact_secrets", rows.redact_secrets(text)),
            ("safe_text", rows.safe_text(text, 4_000)),
        ):
            with self.subTest(via=name):
                self.assertNotIn(survivor, published)
                self.assertIn(redaction_patterns.SECRET_MARKER, published)

    def test_every_html_comment_form_keeps_a_split_key_private_and_prose_intact(self) -> None:
        for form in ("<!-->", "<!--->", "<!-- x --!>", "<!x>", "<?x>", "</ x>", "<!>"):
            with self.subTest(form=form):
                self.assert_masked(_key(form), "A" * 5)
                ordinary = f"ordinary{form}words remain readable"
                self.assertEqual(ordinary, rows.redact_secrets(ordinary))
                self.assertEqual(ordinary, rows.safe_text(ordinary, 4_000))

    def test_the_remaining_default_ignorables_keep_split_keys_private_and_prose_intact(
        self,
    ) -> None:
        points = (
            0x17B4,
            0x17B5,
            0x2065,
            *range(0xFFF0, 0xFFF9),
            0xE0000,
            *range(0xE0002, 0xE0020),
            *range(0xE0080, 0xE0100),
            *range(0xE01F0, 0xE1000),
        )
        for point in points:
            with self.subTest(code_point=hex(point)):
                hidden = chr(point)
                self.assert_masked(_key(hidden), "A" * 5)
                ordinary = f"ordinary{hidden}words remain readable"
                self.assertEqual(ordinary, rows.redact_secrets(ordinary))
                self.assertEqual(ordinary, rows.safe_text(ordinary, 4_000))

    def test_a_hidden_character_in_curl_or_its_user_flag_keeps_the_password_private(self) -> None:
        password = "Synthetic" + "Password123"
        for hidden in self.HIDDEN + self.MARKUP:
            for command in (f"cu{hidden}rl -u", f"curl -{hidden}u", f"curl --us{hidden}er"):
                with self.subTest(hidden=repr(hidden), command=command):
                    self.assert_masked(f"{command} user:{password}", password)

    def test_control_created_boundaries_still_keep_credentials_private(self) -> None:
        value = "Synthetic" + "Control123456"
        for text in (
            "Bearer\x00" + value,
            "curl\x00-u user:" + value,
            "Bear\u200der\x00" + value,
            "Bear<wbr>er\x85" + value,
            "cu<!-->rl\x00-u user:" + value,
        ):
            with self.subTest(text=text):
                self.assertNotIn(value, rows.safe_text(text, 4_000))
                self.assertIn(redaction_patterns.SECRET_MARKER, rows.safe_text(text, 4_000))

    def test_control_bearing_text_is_fully_redacted_only_once_before_it_is_bounded(self) -> None:
        text = "\x1b[32mordinary status\x1b[0m " * 80
        with mock.patch.object(
            rows, "_redaction_spans", wraps=recognition._redaction_spans
        ) as scan:
            self.assertEqual(" [32mordinary status [0m " * 80, rows.safe_text(text, 4_000))
        self.assertEqual(1, scan.call_count)
        with mock.patch.object(
            rows, "_ordinary_key_name_spans", side_effect=AssertionError("no key name")
        ):
            self.assertEqual(" [32mordinary status [0m " * 80, rows.safe_text(text, 4_000))

    def test_a_hidden_character_inside_a_key_body_masks_the_whole_key(self) -> None:
        for hidden in self.HIDDEN + self.MARKUP:
            with self.subTest(hidden=repr(hidden)):
                self.assert_masked(f"rotate {_key(hidden)} now", "A" * 5)

    def test_a_hidden_character_inside_a_key_prefix_masks_the_key(self) -> None:
        # The prefix is what the hint gate and every shape anchor on, so a split there hid the
        # whole key on both paths, not only its tail.
        for hidden in self.HIDDEN + self.MARKUP:
            with self.subTest(hidden=repr(hidden)):
                anthropic = "sk-a" + hidden + "nt-api03-" + "A" * 95
                self.assert_masked(f"rotate {anthropic} now", "A" * 5)
                aws = "AK" + hidden + "IA" + "IOSFODNN7" + "EXAMPLE"
                self.assert_masked(f"export {aws}", "IOSFODNN7")

    def test_a_hidden_character_inside_a_cue_word_masks_its_value(self) -> None:
        for hidden in self.HIDDEN + self.MARKUP:
            with self.subTest(hidden=repr(hidden)):
                self.assert_masked("DB_PASS" + hidden + "WORD=placeholder1 make", "placeholder1")
                self.assert_masked("my_api" + hidden + "_key=placeholder1", "placeholder1")

    def test_every_format_character_is_seen_through(self) -> None:
        # The class is spelled out rather than read from `unicodedata` at import, which would walk
        # every code point on each start. This holds the spelling to the running Python's database
        # (Unicode 15.0 on 3.12 and 17.0 on 3.15 list the same Cf characters).
        format_chars = [chr(cp) for cp in range(0x110000) if unicodedata.category(chr(cp)) == "Cf"]
        self.assertGreater(len(format_chars), 150)
        for char in format_chars:
            with self.subTest(code_point=f"U+{ord(char):04X}"):
                self.assertNotIn("A" * 5, rows.redact_secrets(_key(char)))

    def test_every_control_that_is_not_a_line_break_is_seen_through(self) -> None:
        controls = [chr(cp) for cp in (*range(0x20), *range(0x7F, 0xA0))]
        breaks = set("\t\n\x0b\x0c\r")
        for char in controls:
            if char in breaks:
                continue
            with self.subTest(code_point=f"U+{ord(char):04X}"):
                self.assert_masked(_key(char), "A" * 5)

    def test_ordinary_text_with_joiners_and_formatting_is_left_byte_for_byte(self) -> None:
        for text in (
            # A family emoji is three people joined by ZWJ; a keycap and a heart carry selectors.
            "Ship it \U0001f468\u200d\U0001f469\u200d\U0001f467 today",
            "keycap 1\ufe0f\u20e3 and \u2764\ufe0f and \U0001f468\u200d\U0001f4bb",
            # A subdivision flag is a tag sequence, so every tag character in it must stay.
            "flag \U0001f3f4\U000e0067\U000e0062\U000e0073\U000e0063\U000e0074\U000e007f here",
            # Persian spells words with ZWNJ; Devanagari selects a conjunct form with ZWJ/ZWNJ.
            "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645 this",
            "\u0915\u094d\u200d\u0937 and \u0915\u094d\u200c\u0937",
            "soft\xadhyphen, word\u2060joiner, BOM\ufeff inside",
            "a<wbr>very<wbr/>long<!-- note -->word and <em>emphasis</em>",
            # Cue words on either side of a joiner that is not a credential.
            "the token\u200d is fine and the key\u200c: next",
        ):
            with self.subTest(text=text):
                self.assertEqual(text, rows.redact_secrets(text))
                self.assertEqual(text, rows.safe_text(text, 4_000))

    def test_the_text_around_a_masked_key_keeps_its_joiners(self) -> None:
        persian = "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645"
        emoji = "\U0001f468\u200d\U0001f4bb"
        text = f"{persian} rotate {_key(chr(0x2060))} {emoji}"
        expected = f"{persian} rotate sk-ant-{redaction_patterns.SECRET_MARKER} {emoji}"
        self.assertEqual(expected, rows.redact_secrets(text))
        self.assertEqual(expected, rows.safe_text(text, 4_000))

    def test_long_text_with_a_joiner_is_read_rather_than_withheld(self) -> None:
        lead = "x " * 9_000
        emoji = "\U0001f468\u200d\U0001f4bb"
        text = f"{lead}{emoji} rotate {_key(chr(0x200D))} <!-- done -->"
        published = rows.redact_secrets(text)
        self.assertTrue(published.startswith(lead + emoji))
        self.assertTrue(
            published.endswith(f"sk-ant-{redaction_patterns.SECRET_MARKER} <!-- done -->")
        )

    def test_a_comment_and_a_tag_are_read_in_document_order(self) -> None:
        # Overlapping spans once merged into one, and the merge took the visible text between them
        # with it. A `<!--` inside a quoted attribute is not a comment, and a tag that opens inside a
        # comment is not a tag; either way the key renders whole while the raw text is split.
        body = "api03-" + "A" * 95
        for text in (
            f'<b title="<!--">sk-ant-</b><wbr>{body} -->',
            f'<!-- <b title=" -->sk-ant-<wbr>{body}">',
        ):
            with self.subTest(text=text[:40]):
                self.assertNotIn("A" * 5, rows.redact_secrets(text))

    def test_an_unclosed_comment_hides_nothing_from_the_view(self) -> None:
        # An opener nothing closes is literal text, so a tag after it is still formatting.
        self.assertNotIn("A" * 5, rows.redact_secrets(f"<!-- sk-ant-<wbr>api03-{'A' * 95}"))

    SEPARATORS: ClassVar[tuple[str, ...]] = (
        "\u200b",
        "\u2060",
        "\xad",
        "\ufeff",
        "\x01",
        "\x85",
        "<wbr>",
        "<!-- -->",
    )

    def assert_no_body(self, text: str, runs: tuple[str, ...], tail: str) -> None:
        for name, published in (
            ("redact_secrets", rows.redact_secrets(text)),
            ("safe_text", rows.safe_text(text, 4_000)),
        ):
            with self.subTest(via=name):
                for run in runs:
                    self.assertNotIn(run, published)
                self.assertTrue(published.endswith(tail), published[-40:])

    def test_two_keys_joined_by_a_hidden_separator_are_both_masked(self) -> None:
        # The view reads the two as one run, so its match on the first ran into the second and
        # was written back over the original, taking the second key's prefix with it: the raw
        # scan then had nothing to anchor on and the second body published. The raw scan's own
        # matches are now kept beside the view's.
        first = "sk-ant-api03-" + "A" * 95
        second = "sk-ant-api03-" + "B" * 95
        npm = "npm_" + "C" * 36
        github = "ghp_" + "D" * 36
        for sep in self.SEPARATORS:
            with self.subTest(sep=repr(sep)):
                self.assert_no_body(
                    f"rotate {first}{sep}{second} today", ("A" * 20, "B" * 20), " today"
                )
                self.assert_no_body(
                    f"rotate {npm}{sep}{github} today", ("C" * 20, "D" * 20), " today"
                )

    def test_a_chain_of_keys_each_split_its_own_way_is_masked(self) -> None:
        first = "sk-ant-api03-" + "A" * 95
        for text, runs in (
            (f"{first}\ufeffsk-ant-ap<b></b>i03-{'C' * 95} done", ("A" * 20, "C" * 20)),
            (
                f"{first}\x01sk-ant-api03-{'D' * 40}<b></b>{'D' * 55} done",
                ("A" * 20, "D" * 20),
            ),
        ):
            with self.subTest(text=text[:16]):
                self.assert_no_body(text, runs, " done")

    def test_a_key_behind_a_hidden_character_is_read_from_its_own_start(self) -> None:
        # In the view `x` and the key touch, so the anchor that keeps `sk-` inside a longer word
        # from matching rejected it, while the raw text saw two short runs. A removed span is a
        # boundary, so a match is also tried from just after it.
        for text in (
            "x\u200bnpm_" + "E" * 18 + "\u200b" + "E" * 18 + " done",
            "x<wbr>npm_" + "F" * 18 + "<wbr>" + "F" * 18 + " done",
        ):
            with self.subTest(text=text[:8]):
                self.assert_no_body(text, ("E" * 10, "F" * 10), " done")

    def test_a_control_inside_a_key_leaves_no_tail_in_mask_prose(self) -> None:
        # The later direction's text, which reaches a model: the control used to become a space
        # before anything redacted, so the tail after it went out beside the marker.
        for control in ("\x01", "\x1b", "\x7f", "\x9b"):
            with self.subTest(control=repr(control)):
                key = "sk-ant-api03-" + "A" * 40 + control + "B" * 55
                masked = redaction_prose.mask_prose(f"rotate {key} now")
                self.assertNotIn("B" * 20, masked)
                self.assertNotIn("A" * 20, masked)
                self.assertTrue(masked.endswith(" now"))

    def test_coloured_tool_output_through_mask_prose_reads_as_it_did(self) -> None:
        # Recorded from the branch point: masking first must not change text with no key in it.
        for coloured, expected in (
            (
                "\x1b[31mFAILED\x1b[0m tests/test_x.py::test_y - AssertionError: 2 != 3",
                "[31mFAILED [0m tests/test_x.py::test_y - AssertionError: 2 != 3",
            ),
            (
                "\x1b[1;32m12 passed\x1b[0m in 0.4s\x07 then token=next and \x7fdone",
                "[1;32m12 passed [0m in 0.4s then token="
                + redaction_patterns.SECRET_MARKER
                + " and done",
            ),
        ):
            with self.subTest(coloured=coloured[:12]):
                self.assertEqual(expected, redaction_prose.mask_prose(coloured))

    def test_safe_text_turns_the_added_invisible_characters_into_spaces(self) -> None:
        # What a reader sees: C1 controls, the Arabic letter mark and the Unicode line and
        # paragraph separators each become one space, as a line feed and the other bidi marks
        # already did. Joiners, selectors and the soft hyphen are left for the text that uses them.
        for char in ("\x80", "\x85", "\x9f", "\u061c", "\u2028", "\u2029"):
            with self.subTest(code_point=f"U+{ord(char):04X}"):
                self.assertEqual("a b", rows.safe_text(f"a{char}b", 40))

    def test_a_hidden_boundary_keeps_cued_values_private_even_after_a_credential_prefix(
        self,
    ) -> None:
        for separator in ("\u200b", "<wbr>", "<!--gap-->"):
            for prefix in ("AKIA_ACCESS_", "ASIA_SERVICE_"):
                body = "Synthetic" + "Secret42"
                raw = "word" + separator + prefix + separator + "KEY=" + body
                for clean in (
                    rows.redact_secrets,
                    lambda text: rows.safe_text(text, 10_000),
                    lambda text: rows.redact_clip(text, 10_000),
                ):
                    with self.subTest(separator=separator, prefix=prefix, clean=clean):
                        shown = clean(raw)
                        self.assertNotIn(body, shown)
                        self.assertIn("KEY=…REDACTED", shown)


def mask(line: str) -> str:
    """A command line masked the way a check line is: shell words, one by one."""
    return " ".join(redaction_words.mask_words(shlex.split(line)))


class ScrubValuesTest(unittest.TestCase):
    """`scrub_values` removes masked values from a tail and, with `prose`, a sentence."""

    def test_a_sentence_end_or_bracket_does_not_hide_the_value_in_prose(self) -> None:
        for text in (
            "The agent ran mysql with FakePass99.",
            "It was FakePass99:",
            "It was FakePass99, then it failed",
            "the password (FakePass99) failed",
            "the password FakePass99; then",
        ):
            with self.subTest(text=text):
                out = value_scrub.scrub_values(text, ["FakePass99"], prose=True)
                self.assertNotIn("FakePass99", out)
                self.assertIn(redaction_patterns.SECRET_MARKER, out)

    def test_a_password_quoted_as_user_colon_password_is_scrubbed_in_prose(self) -> None:
        for text in (
            "it used alice:FakePass99 to log in",
            "it ran curl -u alice:FakePass99 x",
        ):
            with self.subTest(text=text):
                out = value_scrub.scrub_values(text, ["FakePass99"], prose=True)
                self.assertNotIn("FakePass99", out)
                self.assertIn("alice:", out)

    def test_a_value_inside_a_longer_word_or_path_stays_in_prose(self) -> None:
        for text in ("it edited test_a.py", "it read src/test/x", "see test.example.com"):
            with self.subTest(text=text):
                self.assertEqual(text, value_scrub.scrub_values(text, ["test"], prose=True))

    def test_the_tail_keeps_the_filename_boundary(self) -> None:
        for text in ("test_a.py", "test-file.py", "src/test", "ran test_a.py ok"):
            with self.subTest(text=text):
                self.assertEqual(text, value_scrub.scrub_values(text, ["test"]))

    def test_the_tail_hides_a_value_on_either_side_of_a_colon(self) -> None:
        values = ["FakeUser11", "FakePass22"]
        for text in (
            "auth FakePass22: denied",
            "password FakePass22:",
            "connect FakePass22:8080 refused",
            "tried FakeUser11:FakePass22 on it",
        ):
            with self.subTest(text=text):
                result = value_scrub.scrub(text, values)
                self.assertTrue(result.complete)
                for value in values:
                    self.assertNotIn(value, result.text)

    def test_the_tail_keeps_ordinary_colons_and_a_value_inside_a_longer_word(self) -> None:
        values = ["FakePass22"]
        for text in (
            "src/app.py:12: warning",
            "12:34:56 started",
            "https://host:8080/path ok",
            "FakePass22x:8080 and FakePass22_y: and FakePass22.py:3",
        ):
            with self.subTest(text=text):
                self.assertEqual(value_scrub.Scrubbed(text, True), value_scrub.scrub(text, values))

    def test_a_masked_number_from_a_wrapper_flag_does_not_wipe_output(self) -> None:
        words = shlex.split("docker run --rm -u 1000:1000 img pytest -q")
        self.assertEqual(
            "1000 passed in 2s",
            value_scrub.scrub_values("1000 passed in 2s", redaction_words.masked_values(words)),
        )

    def test_the_explanation_keeps_words_that_name_no_credential(self) -> None:
        values = value_scrub.explanation_values(
            ["true", "production", "Bearer FakeTok99xx", "main", "4096", "FakePass99"]
        )
        self.assertEqual({"FakeTok99xx", "FakePass99"}, values)


def _top_level_branches(alternation: str) -> list[str]:
    """The branches of a trie alternation's outermost group, read past escapes."""
    body = alternation[3:-1] if alternation.startswith("(?:") else alternation
    branches, depth, start, at = [], 0, 0, 0
    while at < len(body):
        char = body[at]
        if char == "\\":
            at += 2
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "|" and depth == 0:
            branches.append(body[start:at])
            start = at + 1
        at += 1
    branches.append(body[start:])
    return branches


class InlineScriptAndQuoteCostTest(unittest.TestCase):
    def test_an_unlisted_value_flag_does_not_expose_the_script(self) -> None:
        for line in (
            "node --inspect-port 9229 -e 'x(\"FakePass99\")'",
            "node --title foo -e 'x'",
            "ruby -E utf-8 -e 'x'",
            "perl -F , -ane 'x'",
        ):
            with self.subTest(line=line):
                words = shlex.split(line)
                (at,) = command_reads.inline_script_words(words)
                self.assertEqual(words.index("-e") + 1 if "-e" in words else at, at)

    def test_an_unlisted_flag_with_a_path_value_does_not_expose_the_script(self) -> None:
        for line in (
            "node --diagnostic-dir /tmp/x -e 'x(\"FakePass99\")'",
            "node --title ./foo -e 'x(\"FakePass99\")'",
            "node --openssl-config /etc/ssl/o.cnf -e 'x(\"FakePass99\")'",
            "python3 --some-flag lib/mod.py -c 'x(\"FakePass99\")'",
        ):
            with self.subTest(line=line):
                words = shlex.split(line)
                self.assertIn(len(words) - 1, command_reads.inline_script_words(words))

    def test_a_deno_eval_hides_the_script_after_an_unlisted_flag_value(self) -> None:
        words = shlex.split("deno eval --unstable-x foo 'x(\"FakePass99\")'")
        self.assertIn(len(words) - 1, command_reads.inline_script_words(words))

    def test_bun_deno_and_php_inline_scripts_are_opaque_and_shell_wrappers_are_not(self) -> None:
        for line, script in (
            ("bun -e 'x(\"FakePass99\")'", 2),
            ("bun --eval 'x(\"FakePass99\")'", 2),
            ("bun -p 'x(\"FakePass99\")'", 2),
            ("bun --eval='x(\"FakePass99\")'", 1),
            ("deno eval 'x(\"FakePass99\")'", 2),
            ("deno eval --ext ts 'x(\"FakePass99\")'", 4),
            ("php -r 'x(\"FakePass99\");'", 2),
            ("php -r'x(\"FakePass99\");'", 1),
            ("timeout 5 php -r 'x();'", 4),
        ):
            with self.subTest(line=line):
                self.assertEqual(
                    {script}, set(command_reads.inline_script_words(shlex.split(line)))
                )
        for line in ("bash -c 'echo hi'", "sh -c 'echo hi'", "deno test -e x", "bun test"):
            with self.subTest(line=line):
                self.assertEqual({}, command_reads.inline_script_words(shlex.split(line)))

    def test_a_script_file_still_ends_the_scan(self) -> None:
        for line in ("node deploy.js -e prod", "python manage.py -c x", "perl ./run -e x"):
            with self.subTest(line=line):
                self.assertEqual({}, command_reads.inline_script_words(shlex.split(line)))

    def test_a_quote_heavy_result_is_searched_by_a_prefix_tree_at_the_value_cap(self) -> None:
        # A flat alternation tried every branch at every quote: 3.5 s for 100,000 quotes. The
        # tree offers one branch per first character, so a quote costs one branch, not 4,096.
        values = [f"Val{n}secret" for n in range(4096)]
        spellings = tuple(sorted(set().union(*map(value_scrub._spellings, values))))
        alternation = value_scrub._trie_alternation(spellings)
        assert alternation is not None
        self.assertEqual(
            len({spelling[0] for spelling in spellings}), len(_top_level_branches(alternation))
        )
        self.assertEqual(
            "x …REDACTED and Val5secretX …REDACTED",
            value_scrub.scrub_values(
                "x Val5secret and Val5secretX 'Val5secret'", values, prose=True
            ),
        )


def _one_at_a_time_scrub(text: str, values: list[str], *, prose: bool = False) -> str:
    """The scrub as it was before the spellings were combined: three patterns per spelling.

    Kept as the reference the combined alternation must agree with.
    """
    boundary = r"[\w./:@+\-]"
    # A `:` after the value ends it in both modes, as in the combined scrub.
    after = r"(?![\w@+\-]|[./][\w/])" if prose else r"(?![\w./@+\-])"
    spellings = {
        spelling
        for value in values
        for piece in (value, *value.split())
        if len(piece) >= value_scrub.SCRUB_MIN_CHARS
        for spelling in (
            piece,
            shlex.quote(piece),
            "'" + piece.replace("'", "'\\''") + "'",
            piece.replace("'", "'\\''"),
            piece.replace("'", "'\"'\"'"),
        )
    }
    # A `:` before the value no longer shields it in the strict tail either: an echoed
    # `curl -u alice:<password>` is the shape that leaked there.
    before = r"(?<![\w./@+\-])"
    for spelling in sorted(spellings, key=len, reverse=True):
        text = re.sub(
            rf"{before}{re.escape(spelling)}{after}", redaction_patterns.SECRET_MARKER, text
        )
        text = re.sub(
            rf"(?<!{boundary})(-[pP]){re.escape(spelling)}{after}",
            lambda match: match[1] + redaction_patterns.SECRET_MARKER,
            text,
        )
        text = re.sub(
            rf"((?:[A-Za-z][A-Za-z0-9+.-]*://)?[^\s:/@'\"]+:){re.escape(spelling)}(@)",
            lambda match: match[1] + redaction_patterns.SECRET_MARKER + match[2],
            text,
        )
    return text


class ScrubManyValuesTest(unittest.TestCase):
    """One compiled alternation per scrub, and a cap that keeps the newest values."""

    # Measures CPU bounds for overlapping and large value scrubs.
    REAL_TIME_TESTS = True

    VALUES = ("FakePass99", "Fake Pass 77", "it's-Fake88", "FakePass99Longer", "abcd", "abcdef")
    CORPUS = (
        "ran mysql -pFakePass99 then FakePass99. and 'FakePass99' with FakePass99Longer tail",
        "curl -u alice:FakePass99 https://x and alice:FakePass99@host and postgres://u:abcdef@h",
        "echo 'it'\\''s-Fake88' and it's-Fake88 ; abcdefgh abcd abcdef abcdefg abcd_x src/abcd",
        "see test_a.py, FakePass99/x, x/FakePass99, (Fake) 'Fake Pass 77' Pass 77 Fake",
        "nothing to hide in this line at all",
        "",
    )

    def test_the_combined_scrub_agrees_with_the_one_at_a_time_scrub_on_a_mixed_corpus(self) -> None:
        for prose in (False, True):
            for text in self.CORPUS:
                with self.subTest(prose=prose, text=text[:30]):
                    self.assertEqual(
                        _one_at_a_time_scrub(text, list(self.VALUES), prose=prose),
                        value_scrub.scrub_values(text, self.VALUES, prose=prose),
                    )

    def test_prefix_related_values_in_userinfo_position_match_the_one_at_a_time_scrub(self) -> None:
        for values, text in (
            (["Fake99", "Fake99!"], "connect with deploy:Fake99!@db.example.com now"),
            (["d7EA3", "d7EA3."], "u:d7EA3.@h"),
            (["-BB2/", "-BB2/:-1"], "user:-BB2/:-1@host"),
            (["FakeAA11", "FakeAA11-x"], "postgres://u:FakeAA11-x@h/db and u:FakeAA11@h"),
        ):
            for prose in (False, True):
                with self.subTest(text=text, prose=prose):
                    self.assertEqual(
                        _one_at_a_time_scrub(text, values, prose=prose),
                        value_scrub.scrub_values(text, values, prose=prose),
                    )

    def test_a_value_inside_the_marker_is_replaced_once(self) -> None:
        # A later pass reads what an earlier one wrote, so a value the marker itself contains
        # would match inside every marker and grow it until the pass cap.
        for value in ("REDACTED", "EDACTED", "…REDACTED"):
            for prose in (False, True):
                with self.subTest(value=value, prose=prose):
                    out = value_scrub.scrub_values(f"the token is {value} ok", [value], prose=prose)
                    self.assertEqual(f"the token is {redaction_patterns.SECRET_MARKER} ok", out)

    def test_two_distinct_masked_values_touching_are_both_masked(self) -> None:
        for values, text in (
            (["FakeAAAA11", "FakeBBBB22"], "x FakeAAAA11FakeBBBB22 y"),
            (["FakeAAAA11", "FakeBBBB22"], "x FakeBBBB22FakeAAAA11 y"),
            (["FakeAAAA11", "FakeBBBB22", "FakeCCCC33"], "FakeAAAA11FakeBBBB22FakeCCCC33"),
            (["FakeAAAA11", "FakeBBBB22"], "x 'FakeAAAA11FakeBBBB22' y"),
        ):
            for prose in (False, True):
                with self.subTest(text=text, prose=prose):
                    out = value_scrub.scrub_values(text, values, prose=prose)
                    for value in values:
                        self.assertNotIn(value, out)
                    self.assertIn(redaction_patterns.SECRET_MARKER, out)

    def test_two_masked_values_joined_by_a_colon_or_after_a_password_flag_are_all_masked(
        self,
    ) -> None:
        values = ["FakeUser11", "FakePass22", "FakeThird33"]
        for prose, text in (
            (True, "tried FakeUser11:FakePass22 on it"),
            (True, "tried FakeUser11:FakePass22:FakeThird33 on it"),
            (False, "ran mysql -pFakeUser11FakePass22 now"),
            (True, "ran mysql -pFakeUser11FakePass22FakeThird33 now"),
            (False, "ran mysql -pFakeUser11FakePass22FakeThird33 now"),
        ):
            with self.subTest(text=text, prose=prose):
                out = value_scrub.scrub_values(text, values, prose=prose)
                for value in values:
                    self.assertNotIn(value, out)

    def test_values_that_only_share_a_boundary_are_not_joined_into_a_longer_word(self) -> None:
        # One masked value inside a longer word stays: only a run of values is read as masked.
        text = "see FakeAAAA11x and xFakeAAAA11"
        self.assertEqual(text, value_scrub.scrub_values(text, ["FakeAAAA11", "FakeBBBB22"]))

    def test_a_long_run_of_overlapping_values_scrubs_quickly(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        values = ["a" * 4, "a" * 5, "a" * 6]
        started = time.process_time()
        value_scrub.scrub_values("a" * 400 + "-", values)
        self.assertLess(time.process_time() - started, 2.0)

    def test_a_seeded_random_corpus_agrees_with_the_one_at_a_time_scrub(self) -> None:
        rng = random.Random(5001)
        for _ in range(300):
            values = ["".join(rng.choices("ab1!.-/", k=rng.randint(4, 6))) for _ in range(3)]
            values.append(values[0] + rng.choice("!.-/:1"))
            # Whole tokens set apart by spaces: two values touching each other is a different
            # question, since the one-at-a-time loop re-reads its own marker.
            text = " ".join(
                rng.choice(
                    (
                        *values,
                        "user:" + rng.choice(values) + "@h",
                        "http://u:" + rng.choice(values) + "@h/x",
                        "-p" + rng.choice(values),
                        rng.choice(values) + ".",
                        "(" + rng.choice(values) + ")",
                        "x" + rng.choice(values),
                        "word",
                    )
                )
                for _ in range(rng.randint(2, 6))
            )
            for prose in (False, True):
                with self.subTest(values=values, text=text, prose=prose):
                    self.assertEqual(
                        _one_at_a_time_scrub(text, values, prose=prose),
                        value_scrub.scrub_values(text, values, prose=prose),
                    )

    def test_a_scrub_stays_linear_on_a_hundred_thousand_characters(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        # No text here holds the one value, and the early stop would leave nothing to time.
        early = mock.patch.object(value_scrub, "_LOOKED_FOR_FIRST", 0)
        early.start()
        self.addCleanup(early.stop)
        for text in ("a" * 100_000, "a:" * 50_000, "http://" + "a" * 100_000):
            for values in (["FakePass99xyz"], [f"FakePass{i:03d}xyz" for i in range(200)]):
                for prose in (False, True):
                    with self.subTest(text=text[:8], count=len(values), prose=prose):
                        start = time.process_time()
                        value_scrub.scrub_values(text, values, prose=prose)
                        self.assertLess(time.process_time() - start, 2.0)

    def test_a_value_that_prefixes_another_leaves_no_tail(self) -> None:
        out = value_scrub.scrub_values("a abcdef b", ["abcd", "abcdef"])
        self.assertEqual(f"a {redaction_patterns.SECRET_MARKER} b", out)

    def test_a_scrub_over_512_values_is_fast(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        values = [f"FakeSecret{i:04d}Zq" for i in range(512)]
        text = "ran deploy with FakeSecret0511Zq and FakeSecret0000Zq ok. " * 20
        value_scrub.scrub_values("warm", values)
        start = time.process_time()
        out = value_scrub.scrub_values(text, values)
        elapsed = time.process_time() - start
        print(f"scrub of 512 values: {elapsed * 1000:.1f} ms")
        self.assertNotIn("FakeSecret", out)
        self.assertLess(elapsed, 1.0)

    def test_a_value_of_regex_syntax_is_matched_literally(self) -> None:
        out = value_scrub.scrub_values("x a.b*c+d(e z", ["a.b*c+d(e", "(((("])
        self.assertEqual(f"x {redaction_patterns.SECRET_MARKER} z", out)


def _spellings_before_the_budget(values: list[str]) -> set[str]:
    return {
        spelling
        for value in values
        for piece in (value, *value.split())
        if len(piece) >= value_scrub.SCRUB_MIN_CHARS
        for spelling in (
            piece,
            shlex.quote(piece),
            "'" + piece.replace("'", "'\\''") + "'",
            piece.replace("'", "'\\''"),
            piece.replace("'", "'\"'\"'"),
        )
    }


def _scrub_before_the_budget(text: str, values: list[str], *, prose: bool = False) -> str:
    """A frozen copy of the scrub before the spelling budget and the colon lookahead: sixteen
    silent passes and a strict `:`-free after-boundary in prose. A flat longest-first alternation
    stands in for the prefix tree, which reads the same set in the same order.

    Kept as the reference the new scrub must never leave more of a value visible than.
    """
    marker = redaction_patterns.SECRET_MARKER
    spellings = _spellings_before_the_budget(values)

    def patterns(found: set[str]) -> tuple[re.Pattern[str], ...]:
        boundary = r"[\w./:@+\-]"
        after = r"(?![\w@+\-]|[./:][\w/])" if prose else rf"(?!{boundary})"
        before = r"(?<![\w./@+\-])"
        alternation = "|".join(re.escape(s) for s in sorted(found, key=lambda s: (-len(s), s)))
        return (
            re.compile(rf"{before}(?:{alternation}){after}"),
            re.compile(rf"(?<!{boundary})(-[pP])(?>(?:{alternation})+){after}"),
            re.compile(
                rf"((?<![^\s:/@'\"])(?:[A-Za-z][A-Za-z0-9+.-]*://)?[^\s:/@'\"]+:)(?:{alternation})(@)"
            ),
            re.compile(rf"{before}(?>(?:{alternation}){{2,}}){after}"),
            re.compile(rf"(?:{alternation})"),
        )

    def one_pass(text: str, compiled: tuple[re.Pattern[str], ...]) -> str:
        plain, joined_flag, userinfo, touching, inner = compiled
        text = userinfo.sub(lambda match: match[1] + marker + match[2], text)
        text = joined_flag.sub(lambda match: match[1] + marker, text)

        def run(match: re.Match[str]) -> str:
            split = inner.sub(marker, match[0])
            return split if split.replace(marker, "") == "" else marker

        text = touching.sub(run, text)
        return plain.sub(marker, text)

    if not spellings:
        return text
    text = one_pass(text, patterns(spellings))
    later = {spelling for spelling in spellings if spelling not in marker}
    if not later:
        return text
    compiled = patterns(later)
    for _ in range(15):
        scrubbed = one_pass(text, compiled)
        if scrubbed == text:
            break
        text = scrubbed
    return text


@contextmanager
def _counted_compiles() -> Iterator[list[str]]:
    """Every pattern source `value_scrub` compiles inside the block, its cache emptied first."""
    sources: list[str] = []
    real = re.compile

    def counted(pattern: Any, flags: int = 0) -> re.Pattern[str]:
        sources.append(pattern if isinstance(pattern, str) else "")
        return real(pattern, flags)

    value_scrub._scrub_patterns.cache_clear()
    with mock.patch.object(re, "compile", side_effect=counted):
        yield sources
    value_scrub._scrub_patterns.cache_clear()


class AHostileScrubFailsClosedTest(unittest.TestCase):
    """A scrub bounded by the size of what it searches for, which withholds rather than leaks."""

    def test_a_person_who_quotes_forty_masked_values_joined_by_colons_sees_every_one_hidden(
        self,
    ) -> None:
        for count in (17, 40, 400):
            values = [f"FakeChain{i:03d}Zq" for i in range(count)]
            text = "tried " + ":".join(values) + " on it"
            with self.subTest(count=count):
                result = value_scrub.scrub(text, values, prose=True)
                self.assertTrue(result.complete)
                self.assertEqual([], [value for value in values if value in result.text])
                self.assertEqual(
                    "tried " + ":".join([redaction_patterns.SECRET_MARKER] * count) + " on it",
                    result.text,
                )

    def test_a_person_whose_chain_ends_inside_a_file_name_sees_the_end_of_it_and_no_more(
        self,
    ) -> None:
        # Before the budget none of this chain was hidden. A colon now ends a value in prose too,
        # so only the last value stays: it is part of the file name `….py`, as `test` is part of
        # `test.py`. More hidden, never less.
        values = [f"FakeChain{i:03d}Zq" for i in range(40)]
        text = "x " + ":".join(values) + ".py y"
        result = value_scrub.scrub(text, values, prose=True)
        self.assertTrue(result.complete)
        self.assertEqual(
            "x " + ":".join([redaction_patterns.SECRET_MARKER] * 39 + values[39:]) + ".py y",
            result.text,
        )

    def test_a_person_whose_explanation_puts_a_colon_after_a_value_sees_it_hidden(self) -> None:
        values = ["FakePass99", "FakeV01x", "FakeV02x", "FakeV03x"]
        marker = redaction_patterns.SECRET_MARKER
        for text, expected in (
            ("it connected with FakePass99:5432 then", f"it connected with {marker}:5432 then"),
            ("it read FakePass99:src first", f"it read {marker}:src first"),
            (
                "it typed FakeV01x:FakeV02x:word:FakeV03x there",
                f"it typed {marker}:{marker}:word:{marker} there",
            ),
            ("alice:FakePass99 and FakePass99: denied.", f"alice:{marker} and {marker}: denied."),
            ("see FakePass99.py, FakePass99/x and x/FakePass99", None),
        ):
            with self.subTest(text=text):
                result = value_scrub.scrub(text, values, prose=True)
                self.assertTrue(result.complete)
                self.assertEqual(text if expected is None else expected, result.text)

    def test_a_person_never_sees_more_of_a_value_than_the_scrub_before_the_budget_showed(
        self,
    ) -> None:
        marker = redaction_patterns.SECRET_MARKER
        rng = random.Random(5018)
        for colon_values in (False, True):
            alphabet = "ab1!.-/:'" if colon_values else "ab1!.-/'"
            for _ in range(600):
                values = ["".join(rng.choices(alphabet, k=rng.randint(4, 6))) for _ in range(3)]
                values.append(values[0] + rng.choice("!.-/1"))

                def token(values: list[str] = values) -> str:
                    return rng.choice(
                        (*values, "word", "user", rng.choice(values) + rng.choice(values))
                    )

                text = " ".join(
                    rng.choice(("", "(", "'", "-p", "u:", "http://u:"))
                    + ":".join(token() for _ in range(rng.randint(1, 6)))
                    + rng.choice(("", ".", ")", "@h", ".py", ":", "x", ",", "'", ":8080", ":src"))
                    for _ in range(rng.randint(1, 5))
                )
                for prose in (False, True):
                    before = _scrub_before_the_budget(text, values, prose=prose)
                    after = value_scrub.scrub(text, values, prose=prose)
                    with self.subTest(values=values, text=text, prose=prose):
                        self.assertTrue(after.complete)
                        self.assertLessEqual(
                            sum(after.text.count(value) for value in values),
                            sum(before.count(value) for value in values),
                        )
                        self.assertLessEqual(
                            len(after.text.replace(marker, "")), len(before.replace(marker, ""))
                        )

    def test_a_scrub_that_cannot_settle_within_its_passes_shows_the_person_nothing(self) -> None:
        real = value_scrub._scrub_pass

        def never_settles(text: str, patterns: Any, hold: str) -> str:
            return real(text, patterns, hold) + "x"

        values = ["FakeUnsettled99"]
        text = "kept FakeUnsettled99 here and a sentence the person must not half-read"
        with mock.patch.object(value_scrub, "_scrub_pass", side_effect=never_settles) as passes:
            result = value_scrub.scrub(text, values, prose=True)
            calls = passes.call_count
            plain = value_scrub.scrub_values(text, values, prose=True)
        self.assertFalse(result.complete)
        self.assertEqual(redaction_patterns.SECRET_MARKER, result.text)
        self.assertEqual(redaction_patterns.SECRET_MARKER, plain)
        # Four passes over a 1 MiB reply is about 1.2 s; sixteen were silent and unbounded in cost.
        self.assertEqual(4, calls)

    def test_a_chain_after_a_password_flag_is_hidden_whole(self) -> None:
        values = [f"FakeChain{i:03d}Zq" for i in range(40)]
        text = "ran mysql -p" + ":".join(values) + " now"
        result = value_scrub.scrub(text, values, prose=True)
        self.assertTrue(result.complete)
        self.assertEqual([], [value for value in values if value in result.text])

    def test_a_chain_of_four_hundred_values_settles_in_two_passes(self) -> None:
        values = [f"FakeChain{i:03d}Zq" for i in range(400)]
        text = "tried " + ":".join(values) + " on it"
        with mock.patch.object(value_scrub, "_scrub_pass", wraps=value_scrub._scrub_pass) as passes:
            self.assertTrue(value_scrub.scrub(text, values, prose=True).complete)
        self.assertLessEqual(passes.call_count, 2)

    def test_values_heavy_with_quotes_compile_nothing_and_withhold_the_text(self) -> None:
        for values in (
            ["'" * 131_064],
            [" ".join(f"w{i:03d}'" for i in range(26_000))[:131_064]],
        ):
            with self.subTest(shape=values[0][:6]):
                self.assertGreater(
                    value_scrub.spelling_mass(values[0]), value_scrub.SCRUB_SPELLING_MASS_MAX
                )
                with _counted_compiles() as sources:
                    result = value_scrub.scrub("ran it ok", values, prose=True)
                    plain = value_scrub.scrub_values("ran it ok", values)
                self.assertEqual([], sources)
                self.assertFalse(result.complete)
                self.assertEqual(redaction_patterns.SECRET_MARKER, result.text)
                self.assertEqual(redaction_patterns.SECRET_MARKER, plain)

    def test_the_ordinary_press_at_the_budget_still_compiles_and_hides_its_values(self) -> None:
        # 4,096 values of 32 characters is the largest ordinary press, and its spellings weigh
        # exactly the budget. What it compiles is a fixed multiple of that weight, not more.
        values = [f"FakeVal{i:05d}" + "x" * 20 for i in range(4096)]
        mass = sum(value_scrub.spelling_mass(value) for value in values)
        self.assertEqual(value_scrub.SCRUB_SPELLING_MASS_MAX, mass)
        with _counted_compiles() as sources:
            result = value_scrub.scrub(f"ran with {values[3]} ok", values, prose=True)
        self.assertTrue(result.complete)
        self.assertEqual(f"ran with {redaction_patterns.SECRET_MARKER} ok", result.text)
        self.assertLessEqual(len(sources), 10)
        self.assertLessEqual(sum(map(len, sources)), 20 * value_scrub.SCRUB_SPELLING_MASS_MAX)

    def test_one_spelling_past_the_budget_compiles_nothing(self) -> None:
        values = [f"FakeVal{i:05d}" + "x" * 20 for i in range(4096)] + ["FakeOneMore"]
        with _counted_compiles() as sources:
            result = value_scrub.scrub("ran with FakeOneMore ok", values, prose=True)
        self.assertEqual([], sources)
        self.assertFalse(result.complete)

    def test_values_that_each_extend_the_last_are_withheld_never_searched_flat(self) -> None:
        # Under a lowered recursion limit too: 500 chained values once overflowed it compiling,
        # and the depth is now read without recursing and nothing is compiled past it.
        original = sys.getrecursionlimit()
        depth = 0
        frame: Any = sys._getframe()
        while frame is not None:
            depth += 1
            frame = frame.f_back
        for values in (
            ["!" * count + "x" for count in range(3, 103)],
            ["Tok" + "a" * count for count in range(1, 200)],
        ):
            with self.subTest(count=len(values)):
                sys.setrecursionlimit(depth + 150)
                try:
                    with _counted_compiles() as sources:
                        result = value_scrub.scrub(f"saw {values[-1]} and {values[3]} ok", values)
                finally:
                    sys.setrecursionlimit(original)
                self.assertEqual([], sources)
                self.assertFalse(result.complete)
                self.assertEqual(redaction_patterns.SECRET_MARKER, result.text)

    def test_values_nested_forty_deep_are_searched_and_forty_one_are_withheld(self) -> None:
        def chain(depth: int) -> list[str]:
            # Each value extends the last by one character past a shared head, so each is one
            # more nested group; the quoted spellings nest the same way, one level apart.
            values = ["Tok" + "a" * count for count in range(1, depth + 1)]
            spellings = tuple(sorted(set().union(*map(value_scrub._spellings, values))))
            root: dict[str, Any] = {}
            for spelling in spellings:
                node = root
                for char in spelling:
                    node = node.setdefault(char, {})
                node[""] = {}
            self.assertEqual(depth, value_scrub._trie_depth(root))
            return values

        searched = chain(value_scrub._TRIE_DEPTH_MAX)
        result = value_scrub.scrub(f"saw {searched[-1]} and {searched[0]} ok", searched)
        self.assertEqual(
            value_scrub.Scrubbed(
                f"saw {redaction_patterns.SECRET_MARKER} and {redaction_patterns.SECRET_MARKER} ok",
                True,
            ),
            result,
        )
        deeper = chain(value_scrub._TRIE_DEPTH_MAX + 1)
        self.assertEqual(
            value_scrub.Scrubbed(redaction_patterns.SECRET_MARKER, False),
            value_scrub.scrub(f"saw {deeper[0]}", deeper),
        )
        self.assertEqual(40, value_scrub._TRIE_DEPTH_MAX)

    def test_values_with_too_many_distinct_first_characters_are_withheld(self) -> None:
        # The compiled root has one branch per distinct first character and every candidate
        # position tries them all, so the scan costs text x first characters: 4,096 CJK-led
        # values took 2.4 s over 120,000 characters of CJK text. Past the cap nothing compiles.
        cap = value_scrub._ROOT_FANOUT_MAX
        values = [chr(0x4E00 + i) + "abc" for i in range(cap + 1)]
        with _counted_compiles() as sources:
            result = value_scrub.scrub(f"saw {values[0]} ok", values)
        self.assertEqual([], sources)
        self.assertEqual(value_scrub.Scrubbed(redaction_patterns.SECRET_MARKER, False), result)

    def test_values_at_the_first_character_cap_are_searched_and_gated(self) -> None:
        # One first character short of the cap: the shell-quoted forms lead with `'`.
        cap = value_scrub._ROOT_FANOUT_MAX
        values = [chr(0x4E00 + i) + "abc" for i in range(cap - 1)]
        text = "密码 " + " ".join(values[::7]) + " 密码"
        expected = (
            "密码 " + " ".join([redaction_patterns.SECRET_MARKER] * len(values[::7])) + " 密码"
        )
        self.assertEqual(value_scrub.Scrubbed(expected, True), value_scrub.scrub(text, values))
        # Every start pattern asks for a first character before it tries the root, so a position
        # that cannot begin a value costs one set test, not one trial per branch.
        patterns = value_scrub._scrub_patterns(
            tuple(sorted(value_scrub._spellings(values[0]))), False
        )
        assert patterns is not None
        for starts in (patterns.single_starts, patterns.flag_starts, patterns.run_starts):
            self.assertIn("(?=[", starts.pattern)

    def test_the_first_character_cap_leaves_the_ordinary_press_alone(self) -> None:
        # Every printable ASCII character leads a value, with the quote forms: 95 distinct.
        values = [chr(code) + "FakeSecret99" for code in range(0x21, 0x7F)]
        self.assertLess(
            len({spelling[0] for v in values for spelling in value_scrub._spellings(v)}),
            value_scrub._ROOT_FANOUT_MAX,
        )
        self.assertTrue(value_scrub.scrub("ran FakeSecret99 ok", values).complete)

    def test_a_marker_substring_value_compiles_no_more_than_any_other(self) -> None:
        # A value inside the marker once forced a second, uncounted compile of the same set.
        with _counted_compiles() as control:
            value_scrub.scrub("ran with FakeValue99 ok", ["FakeValue99", "FakeOther88"])
        with _counted_compiles() as marked:
            value_scrub.scrub("ran with FakeValue99 ok", ["FakeValue99", "REDACTED"])
        self.assertGreater(len(control), 0)
        self.assertEqual(len(control), len(marked))

    def test_a_tail_chain_of_four_values_hides_every_one(self) -> None:
        values = ["FakeV01x", "FakeV02x", "FakeV03x", "FakeV04x"]
        result = value_scrub.scrub("auth " + ":".join(values) + " failed", values)
        self.assertEqual(
            value_scrub.Scrubbed(
                "auth " + ":".join([redaction_patterns.SECRET_MARKER] * 4) + " failed", True
            ),
            result,
        )

    def test_a_prefix_chain_within_the_depth_cap_is_still_searched(self) -> None:
        values = ["Tok" + "a" * count for count in range(1, 30)]
        result = value_scrub.scrub("x " + values[-1] + "b and " + values[-1] + " y", values)
        self.assertTrue(result.complete)
        self.assertEqual(
            "x " + values[-1] + "b and " + redaction_patterns.SECRET_MARKER + " y", result.text
        )


class _CountedInner:
    """The single-spelling pattern of a scrub, counting the matches the run reader asks of it."""

    def __init__(self, pattern: re.Pattern[str]) -> None:
        self.pattern = pattern
        self.calls = 0

    def match(self, string: str, pos: int = 0, endpos: int = sys.maxsize) -> re.Match[str] | None:
        self.calls += 1
        return self.pattern.match(string, pos, endpos)

    def sub(self, repl: str, string: str) -> str:
        self.calls += 1
        return self.pattern.sub(repl, string)


def _old_mask_runs(text: str, spellings: tuple[str, ...], *, prose: bool) -> str:
    """A frozen copy of the run pass as one regex: two or more touching spellings, atomic, then
    the after-boundary, both ASCII and the before-boundary admitting a literal escape. Kept as the
    reference the run reader must agree with byte for byte."""
    alternation = value_scrub._trie_alternation(spellings)
    assert alternation is not None
    word = "A-Za-z0-9_"
    before = rf"(?:(?<![{word}./@+\-])|(?<=\\[abefnrtv]))"
    after = rf"(?![{word}@+\-]|[./][{word}/])" if prose else rf"(?![{word}./@+\-])"
    run = re.compile(rf"{before}(?>(?:{alternation}){{2,}}){after}")
    inner = re.compile(rf"(?:{alternation})")
    return run.sub(
        lambda match: value_scrub._mask_run(match[0], inner, redaction_patterns.SECRET_MARKER), text
    )


class TouchingRunsAreReadInLinearWork(unittest.TestCase):
    """A run of touching values is read by following each value's longest spelling once."""

    SHAPES: ClassVar[tuple[tuple[tuple[str, ...], Callable[[int], str]], ...]] = (
        # A value that starts with a colon: every `:` restarted the run regex to the text's end.
        (("FakeWxyz", ":FakeWxyz"), lambda k: " " + "FakeWxyz:" * k + "FakeWxyz.py"),
        # A value led by a character the before-boundary admits: the same restart after each `!`.
        (("FakeWxyz", "!FakeWxyz"), lambda k: " " + "!FakeWxyz" * k + ".py"),
    )

    def work(self, values: tuple[str, ...], text: str, *, prose: bool) -> int:
        spellings = tuple(sorted(set().union(*map(value_scrub._spellings, values))))
        patterns = value_scrub._scrub_patterns(spellings, prose)
        assert patterns is not None
        counted = _CountedInner(patterns.inner)
        value_scrub._mask_runs(
            text,
            patterns.run_starts,
            counted,
            patterns.after,
            redaction_patterns.SECRET_MARKER,
        )
        return counted.calls

    def test_a_run_of_values_that_restart_at_every_colon_costs_twice_as_much_at_twice_the_length(
        self,
    ) -> None:
        for values, make in self.SHAPES:
            for prose in (False, True):
                with self.subTest(values=values, prose=prose):
                    small = self.work(values, make(2_000), prose=prose)
                    large = self.work(values, make(4_000), prose=prose)
                    self.assertGreater(small, 0)
                    self.assertLess(large, 2.2 * small, (small, large))

    def test_a_run_whose_end_fails_the_boundary_is_not_retried_with_a_shorter_first_value(
        self,
    ) -> None:
        # The run regex is atomic: `aaaab` then `xxxx` ends inside `xxxxx` and fails, and it does
        # not go back to `aaaa` then `bxxxxx`, which would end at the space and pass.
        values = ("aaaa", "aaaab", "xxxx", "bxxxxx")
        spellings = tuple(sorted(set().union(*map(value_scrub._spellings, values))))
        text = "see aaaabxxxxx now"
        for prose in (False, True):
            patterns = value_scrub._scrub_patterns(spellings, prose)
            assert patterns is not None
            with self.subTest(prose=prose):
                self.assertEqual(text, _old_mask_runs(text, spellings, prose=prose))
                self.assertEqual(
                    text,
                    value_scrub._mask_runs(
                        text, patterns.run_starts, patterns.inner, patterns.after, "\ufdd0"
                    ),
                )

    def test_the_run_reader_masks_exactly_what_the_run_regex_masked(self) -> None:
        rng = random.Random(5018)
        cases = steps.sample(1_500, 300)
        alphabets = (
            "a b'\"1:",
            "\u00e9\u5bc6:a",
            "ab1!.-/:'",
            "ab1!.-/'",
            "abcd1:",
            "Fk9:",
            "ab:",
            "a!:",
        )
        compared = 0
        for _ in range(cases):
            alphabet = rng.choice(alphabets)
            values = [
                "".join(rng.choices(alphabet, k=rng.randint(2, 7)))
                for _ in range(rng.randint(1, 4))
            ]
            values.append(values[0] + rng.choice("!.-/1:"))

            def token(values: list[str] = values) -> str:
                return rng.choice(
                    (
                        *values,
                        "word",
                        "user",
                        "".join(rng.choice(values) for _ in range(rng.randint(2, 4))),
                    )
                )

            text = " ".join(
                rng.choice(("", "(", "'", "-p", "u:", "http://u:", "alice:", "x ", ":", "!"))
                + rng.choice((":", "", "", "!")).join(token() for _ in range(rng.randint(1, 6)))
                + rng.choice(
                    ("", ".", ")", "@h", ".py", ":", "x", ",", "'", ":8080", ":src", ": denied")
                )
                for _ in range(rng.randint(1, 5))
            )
            spellings = tuple(sorted(set().union(*map(value_scrub._spellings, values))))
            if not spellings:
                continue
            for prose in (False, True):
                patterns = value_scrub._scrub_patterns(spellings, prose)
                if patterns is None:
                    continue
                current = text
                for _ in range(3):
                    with self.subTest(values=values, text=current, prose=prose):
                        self.assertEqual(
                            _old_mask_runs(current, spellings, prose=prose),
                            value_scrub._mask_runs(
                                current,
                                patterns.run_starts,
                                patterns.inner,
                                patterns.after,
                                redaction_patterns.SECRET_MARKER,
                            ),
                        )
                    compared += 1
                    current = value_scrub._scrub_pass(current, patterns, "\ufdd0")
        self.assertGreater(compared, cases * 3)


def _scrub_on_main(  # noqa: C901, PLR0911 - a frozen copy keeps the shape it was copied in
    text: str, values: list[str], *, prose: bool = False
) -> str | None:
    """A frozen copy of the scrub before ASCII boundaries, escape separators and the stand-in:
    Unicode `\\w` boundaries, a flag lookbehind that still lists `:`, the marker read back as text,
    and later passes that drop every spelling the marker contains. None where it withheld.

    Kept as the reference the scrub must never leave more of a value visible than, on realistic
    and credential-shaped corpora.
    """
    marker = redaction_patterns.SECRET_MARKER
    spellings = set().union(*map(value_scrub._spellings, values))
    if not spellings:
        return text
    if sum(map(len, spellings)) > value_scrub.SCRUB_SPELLING_MASS_MAX:
        return None

    def compiled(found: set[str]) -> tuple[re.Pattern[str], ...] | None:
        alternation = value_scrub._trie_alternation(tuple(sorted(found)))
        if alternation is None:
            return None
        before = r"(?<![\w./@+\-])"
        after = r"(?![\w@+\-]|[./][\w/])" if prose else r"(?![\w./@+\-])"
        return (
            re.compile(rf"{before}(?:{alternation}){after}"),
            re.compile(rf"(?<![\w./:@+\-])(-[pP])(?>(?:{alternation})+){after}"),
            re.compile(
                rf"((?<![^\s:/@'\"])(?:[A-Za-z][A-Za-z0-9+.-]*://)?[^\s:/@'\"]+:)(?:{alternation})(@)"
            ),
            re.compile(rf"{before}(?>(?:{alternation}){{2,}}){after}"),
            re.compile(rf"(?:{alternation})"),
        )

    def one_pass(text: str, patterns: tuple[re.Pattern[str], ...]) -> str:
        plain, joined_flag, userinfo, touching, inner = patterns
        text = userinfo.sub(lambda match: match[1] + marker + match[2], text)
        text = joined_flag.sub(lambda match: match[1] + marker, text)

        def run(match: re.Match[str]) -> str:
            split = inner.sub(marker, match[0])
            return split if split.replace(marker, "") == "" else marker

        text = touching.sub(run, text)
        return plain.sub(marker, text)

    first = compiled(spellings)
    if first is None:
        return None
    text = one_pass(text, first)
    later = {spelling for spelling in spellings if spelling not in marker}
    if not later:
        return text
    patterns = compiled(later)
    if patterns is None:
        return None
    for _ in range(3):
        scrubbed = one_pass(text, patterns)
        if scrubbed == text:
            return text
        text = scrubbed
    return None


def _value_pieces(values: list[str]) -> set[str]:
    """Each value, or each five-character piece of a longer one: what a reader could recognise."""
    pieces: set[str] = set()
    for value in values:
        if len(value) <= 5:
            pieces.add(value)
        else:
            pieces.update(value[at : at + 5] for at in range(len(value) - 4))
    return pieces


def _credential_case(rng: random.Random) -> tuple[list[str], str]:
    """Credential-shaped values, separated the way real output separates them."""

    def credential() -> str:
        return "Fake" + "".join(rng.choices("ABCxyz0123456789!_", k=rng.randint(4, 10)))

    values = [credential() for _ in range(rng.randint(1, 5))]
    if rng.random() < 0.3:
        values.append(values[0] + rng.choice("!.-/1"))
    parts = []
    for _ in range(rng.randint(1, 8)):
        parts.append(
            rng.choice(("", "alice:", "postgres://bob:", "-p", "user=", "token ", "'", '"', "x/"))
        )
        parts.append(rng.choice(values) if rng.random() < 0.8 else rng.choice(("word", "src")))
        parts.append(
            rng.choice(
                (":", " ", ": ", "@", "/", ".", ",", "'", "=", " -p", "\n", "\t", ")", ":5432")
            )
            if rng.random() < 0.8
            else rng.choice(("", ": denied", ".py", "@host"))
        )
    return values, "".join(parts)


def _colon_value_case(rng: random.Random) -> tuple[list[str], str]:
    """Values that themselves hold a colon, as a host:port or user:pass does, touching or not."""

    def credential() -> str:
        head = "Fake" + "".join(rng.choices("ABxy01!", k=rng.randint(3, 6)))
        return (
            head + rng.choice((":", ":", "")) + "".join(rng.choices("ABxy01", k=rng.randint(0, 4)))
        )

    values = [credential() for _ in range(rng.randint(1, 4))]
    parts = []
    for _ in range(rng.randint(1, 7)):
        parts.append(rng.choice(("", " ", "alice:", "-p", "'", "(", "://u:", "x ")))
        parts.append(rng.choice(values))
        parts.append(
            rng.choice((" ", "", ":", ".", ")", ": denied", ":8080", ".py", "@h", ",", "'"))
        )
    return values, "".join(parts)


def _escape_case(rng: random.Random) -> tuple[list[str], str]:
    """Values beside colour codes, literal escapes, non-ASCII letters and password flags."""

    def credential() -> str:
        head = rng.choice(("Fake", "F", "\u5bc6", "\u00e9", "x"))
        return head + "".join(rng.choices("ABxy019!_\u00e9\u5bc6:-p", k=rng.randint(3, 9)))

    values = [credential() for _ in range(rng.randint(1, 4))]
    if rng.random() < 0.3:
        values.append(values[0] + rng.choice("!.-/1:\u00e9"))
    before = (
        *("", " ", "\x1b[1m", "\x1b[38;5;196m", "\x1b[0m", "\x1b[2K\x1b[1G", "\x1b(B", "\\n"),
        *("\\t", "\\r", "\\\\n", "\u5bc6\u7801", "\u00e9", "\uff10", "-p", " -p", ":-p"),
        *("alice:", "'", "\x1b[", "\x1b", "x", "m", "\\"),
    )
    after = (
        *("", " ", "\x1b[0m", "\\n", "\u9519\u8bef", "\u00e9", ".", ":", ".py", "x", "'"),
        *("\x1b[K", "\\"),
    )
    parts = []
    for _ in range(rng.randint(1, 7)):
        parts.append(rng.choice(before))
        parts.append(rng.choice(values) if rng.random() < 0.85 else "word")
        parts.append(rng.choice(after))
    return values, "".join(parts)


_NONCHARACTERS: Final = frozenset(chr(code) for code in range(0xFDD0, 0xFDF0))


class AnEscapeOrANonAsciiLetterShieldsNoValueTest(unittest.TestCase):
    """Only an ASCII letter, digit or `_`, or a filename character, makes a value part of a word."""

    def assert_scrubs(self, values: list[str], cases: tuple[tuple[str, str], ...]) -> None:
        for prose in (False, True):
            for text, expected in cases:
                with self.subTest(text=repr(text), prose=prose):
                    self.assertEqual(
                        value_scrub.Scrubbed(expected, True),
                        value_scrub.scrub(text, values, prose=prose),
                    )

    def test_a_masked_value_after_a_colour_code_is_hidden_and_the_code_is_kept(self) -> None:
        m = redaction_patterns.SECRET_MARKER
        self.assert_scrubs(
            ["FakePass99"],
            (
                ("pw \x1b[1mFakePass99\x1b[0m done", f"pw \x1b[1m{m}\x1b[0m done"),
                ("pw \x1b[38;5;196mFakePass99\x1b[0m", f"pw \x1b[38;5;196m{m}\x1b[0m"),
                ("\x1b[2K\x1b[1GFakePass99", f"\x1b[2K\x1b[1G{m}"),
                ("user\x1b[2mFakePass99", f"user\x1b[2m{m}"),
                ("\x1b(BFakePass99 ok", f"\x1b(B{m} ok"),
            ),
        )

    def test_a_masked_value_after_a_literal_newline_or_tab_escape_is_hidden(self) -> None:
        m = redaction_patterns.SECRET_MARKER
        self.assert_scrubs(
            ["FakePass99"],
            (
                ('echo "line1\\nFakePass99"', f'echo "line1\\n{m}"'),
                ('echo "a\\tFakePass99"', f'echo "a\\t{m}"'),
                ("x\\rFakePass99", f"x\\r{m}"),
                ('echo "FakePass99\\nnext"', f'echo "{m}\\nnext"'),
            ),
        )

    def test_a_masked_value_beside_a_non_ascii_letter_is_hidden(self) -> None:
        m = redaction_patterns.SECRET_MARKER
        self.assert_scrubs(
            ["FakeV01x", "FakeV02x"],
            (
                ("\u5bc6\u7801FakeV01x\u9519\u8bef", f"\u5bc6\u7801{m}\u9519\u8bef"),
                ("\u00e9FakeV01x", f"\u00e9{m}"),
                ("FakeV01x\u00e9", f"{m}\u00e9"),
                ("\uff10FakeV01x", f"\uff10{m}"),
                ("\u5bc6\u7801FakeV01xFakeV02x\u9519\u8bef", f"\u5bc6\u7801{m}{m}\u9519\u8bef"),
                ("\u00e9-pFakeV01x", f"\u00e9-p{m}"),
                ("\u5bc6-pFakeV01xFakeV02x\u00e9", f"\u5bc6-p{m}\u00e9"),
            ),
        )

    def test_a_second_password_flag_after_a_colon_is_hidden(self) -> None:
        m = redaction_patterns.SECRET_MARKER
        self.assert_scrubs(
            ["FakeV01x", "FakeV02x"],
            (
                ("-pFakeV01x:-pFakeV02x", f"-p{m}:-p{m}"),
                ("mysql -pFakeV01x:-PFakeV02x now", f"mysql -p{m}:-P{m} now"),
            ),
        )

    def test_a_masked_value_after_a_long_or_three_byte_or_eight_bit_escape_is_hidden(self) -> None:
        # A 24-bit foreground and background in one SGR runs to 33 parameter bytes, SS3 (`\x1bO`)
        # takes one more byte, and U+009B is CSI in one character.
        m = redaction_patterns.SECRET_MARKER
        long_sgr = "\x1b[38;2;255;255;255;48;2;255;255;255m"
        self.assert_scrubs(
            ["FakePass99"],
            (
                (f"pw {long_sgr}FakePass99\x1b[0m", f"pw {long_sgr}{m}\x1b[0m"),
                ("pw \x1bOAFakePass99 ok", f"pw \x1bOA{m} ok"),
                ("pw \x9b31mFakePass99 ok", f"pw \x9b31m{m} ok"),
                ("pw \x1b[" + "1;" * 200 + "mFakePass99", "pw \x1b[" + "1;" * 200 + f"m{m}"),
            ),
        )

    def test_an_escape_that_ends_in_a_colon_leaves_a_userinfo_value_masked(self) -> None:
        # Only an escape whose last byte would join the value to a word is separated: a separator
        # after `:` split the userinfo head from its value.
        m = redaction_patterns.SECRET_MARKER
        self.assert_scrubs(
            ["FakePass99"],
            (
                ("u \x1b:FakePass99@host", f"u \x1b:{m}@host"),
                ("alice\x1b(:FakePass99@host", f"alice\x1b(:{m}@host"),
            ),
        )

    def test_a_value_that_begins_with_an_escapes_last_byte_stays_hidden(self) -> None:
        # The escape's final byte is the value's first character: a separator after the escape
        # would cut the value in two and show all of it.
        m = redaction_patterns.SECRET_MARKER
        self.assert_scrubs(
            ["FakeV99x"],
            (
                ("\x1bFakeV99x ok", f"\x1b{m} ok"),
                ("\x1b[FakeV99x ok", f"\x1b[{m} ok"),
                ("\x1b(FakeV99x ok", f"\x1b({m} ok"),
                ("\x1b[1;FakeV99x ok", f"\x1b[1;{m} ok"),
            ),
        )

    def test_a_value_that_holds_an_escape_stays_hidden(self) -> None:
        # No escape is separated when a value holds one, since a separator could fall inside it.
        m = redaction_patterns.SECRET_MARKER
        self.assert_scrubs(
            ["Fake\x1b[1mV99x"],
            (
                ("see Fake\x1b[1mV99x ok", f"see {m} ok"),
                ("\x1b[0m Fake\x1b[1mV99x", f"\x1b[0m {m}"),
            ),
        )

    def test_output_with_no_masked_value_keeps_every_colour_code_and_escape(self) -> None:
        text = (
            "\x1b[32m1 passed\x1b[0m in \x1b[1m2s\x1b[0m\n\x1b[2K\x1b[1Gtests/test_a.py ...\n"
            'echo "a\\tb\\nc"\n\u5bc6\u7801\u9519\u8bef \u00e9t\u00e9 \uff10\x1b(B\x1b'
        )
        for prose in (False, True):
            with self.subTest(prose=prose):
                self.assertEqual(
                    value_scrub.Scrubbed(text, True),
                    value_scrub.scrub(text, ["FakePass99"], prose=prose),
                )
                masked = value_scrub.scrub(text + " FakePass99", ["FakePass99"], prose=prose)
                self.assertEqual(
                    value_scrub.Scrubbed(text + " " + redaction_patterns.SECRET_MARKER, True),
                    masked,
                )

    def test_a_value_that_starts_with_the_marker_or_holds_it_stays_hidden(self) -> None:
        # The marker is held as one character while the passes run, so a value that reads into
        # an upstream marker would no longer be found unless the marker is left as it was.
        for value, text in (
            ("REDACTEDxyz1", "x \u2026REDACTEDxyz1 y"),
            ("ab\u2026REDACTEDcd", "x ab\u2026REDACTEDcd y"),
            ("\u2026REDACTEDzz", "x \u2026REDACTEDzz y"),
        ):
            for prose in (False, True):
                with self.subTest(value=value, prose=prose):
                    result = value_scrub.scrub(text, [value], prose=prose)
                    self.assertTrue(result.complete)
                    self.assertNotIn(value, result.text)

    def test_a_text_that_holds_every_stand_in_is_withheld(self) -> None:
        text = "".join(sorted(_NONCHARACTERS)) + " FakePass99"
        self.assertEqual(
            value_scrub.Scrubbed(redaction_patterns.SECRET_MARKER, False),
            value_scrub.scrub(text, ["FakePass99"]),
        )

    def test_a_text_that_leaves_one_stand_in_free_is_withheld(self) -> None:
        # A masked value and an escape separator each need one.
        text = "".join(sorted(_NONCHARACTERS)[1:]) + " FakePass99"
        self.assertEqual(
            value_scrub.Scrubbed(redaction_patterns.SECRET_MARKER, False),
            value_scrub.scrub(text, ["FakePass99"]),
        )

    def test_a_stand_in_is_never_a_character_of_a_masked_value(self) -> None:
        # Were the masked value held as U+FDD0, the next pass would read `<held>!tail` as the
        # second value and hide `!tail` too.
        m = redaction_patterns.SECRET_MARKER
        for prose in (False, True):
            with self.subTest(prose=prose):
                self.assertEqual(
                    value_scrub.Scrubbed(f"{m}!tail ok", True),
                    value_scrub.scrub(
                        "FakePass99!tail ok", ["FakePass99", "\ufdd0!tail"], prose=prose
                    ),
                )


class TouchingValuesAreHiddenWhicheverWasHiddenFirstTest(unittest.TestCase):
    """A value touching one already hidden is hidden too, and the scrub settles in its passes."""

    def test_a_person_never_sees_a_value_that_touches_one_already_hidden(self) -> None:
        for values, text in (
            (
                ["ba1:b", "d1dda1c", ":abb", "ba1:b!"],
                "ba1:b:abbd1dda1cd1dda1cba1:bd1dda1cba1:bba1:b!ba1:b!d",
            ),
        ):
            for prose in (False, True):
                with self.subTest(text=text, prose=prose):
                    result = value_scrub.scrub(text, values, prose=prose)
                    self.assertTrue(result.complete)
                    self.assertEqual([], [value for value in values if value in result.text])
        # The last value is part of the word `#Fake11b!!h`, as `test` is part of `test.py`; every
        # value before it is hidden.
        m = redaction_patterns.SECRET_MARKER
        for prose in (False, True):
            self.assertEqual(
                value_scrub.Scrubbed(f"alice:{m}{m}{m}#Fake11b!!h", True),
                value_scrub.scrub(
                    "alice:FakeAAb!!#Fake11b!!FakeAAb!!#Fake11b!!h",
                    ["FakeAAb!!", "#Fake11b!!"],
                    prose=prose,
                ),
            )

    def test_a_value_right_after_a_marker_already_in_the_text_is_hidden(self) -> None:
        # The marker ends in a letter, so it once made the value after it part of a longer word.
        m = redaction_patterns.SECRET_MARKER
        for prose in (False, True):
            with self.subTest(prose=prose):
                self.assertEqual(
                    value_scrub.Scrubbed(f"ran -p{m}{m} and {m}:{m} ok", True),
                    value_scrub.scrub(
                        f"ran -p{m}FakePass99 and {m}:FakePass99 ok", ["FakePass99"], prose=prose
                    ),
                )

    def test_a_person_whose_masked_value_is_a_piece_of_the_marker_has_every_copy_hidden(
        self,
    ) -> None:
        # Every pass once dropped a spelling the marker contains, so a bare `REDACTED` the first
        # pass left was never searched again and the scrub said it was complete.
        m = redaction_patterns.SECRET_MARKER
        for prose in (False, True):
            with self.subTest(prose=prose):
                self.assertEqual(
                    value_scrub.Scrubbed(f"{m}:{m}@h", True),
                    value_scrub.scrub("'REDACTED':REDACTED@h", ["REDACTED", "EDAC"], prose=prose),
                )

    def test_touching_colon_bearing_values_are_hidden_wherever_the_one_at_a_time_scrub_hid_them(
        self,
    ) -> None:
        rng = random.Random(5078)
        for _ in range(1_000):
            values, text = _colon_value_case(rng)
            for prose in (False, True):
                result = value_scrub.scrub(text, values, prose=prose)
                reference = _one_at_a_time_scrub(text, values, prose=prose)
                with self.subTest(values=values, text=text, prose=prose):
                    self.assertTrue(result.complete)
                    self.assertLessEqual(
                        sum(result.text.count(value) for value in values),
                        sum(reference.count(value) for value in values),
                    )

    def test_a_chain_of_touching_values_is_never_withheld_for_want_of_passes(self) -> None:
        rng = random.Random(5078)
        withheld: list[tuple[list[str], str, bool]] = []
        for _ in range(1_000):
            alphabet = rng.choice(("ab1!.-/:'", "ab1!.-/'", "abcd1:", "Fk9:"))
            values = ["".join(rng.choices(alphabet, k=rng.randint(4, 7))) for _ in range(3)]
            values.append(values[0] + rng.choice("!.-/1:"))

            def token(values: list[str] = values) -> str:
                return "".join(rng.choice(values) for _ in range(rng.randint(1, 3)))

            text = " ".join(
                rng.choice(("", "(", "'", "-p", "u:", "http://u:", "alice:", "x "))
                + rng.choice((":", "", "")).join(token() for _ in range(rng.randint(1, 6)))
                + rng.choice(("", ".", ")", "@h", ".py", ":", "x", ",", "'", ":8080", ": denied"))
                for _ in range(rng.randint(1, 5))
            )
            withheld.extend(
                (values, text, prose)
                for prose in (False, True)
                if not value_scrub.scrub(text, values, prose=prose).complete
            )
        self.assertEqual([], withheld)


class NeverMoreVisibleThanTheScrubBeforeTheBoundariesTest(unittest.TestCase):
    """On realistic and credential-shaped text, the scrub hides at least what it hid before, and
    withholds nothing."""

    def test_no_value_or_piece_of_one_is_shown_more_often_than_before(self) -> None:
        for name, case in (
            ("credentials", _credential_case),
            ("colon values", _colon_value_case),
            ("escapes", _escape_case),
        ):
            rng = random.Random(f"{name}-5077")
            shown = []
            for _ in range(300):
                values, text = case(rng)
                pieces = _value_pieces(values)
                for prose in (False, True):
                    result = value_scrub.scrub(text, values, prose=prose)
                    before = _scrub_on_main(text, values, prose=prose)
                    with self.subTest(corpus=name, values=values, text=repr(text), prose=prose):
                        self.assertTrue(result.complete)
                        self.assertEqual(set(), _NONCHARACTERS & set(result.text))
                    if before is not None and any(
                        result.text.count(piece) > before.count(piece) for piece in pieces
                    ):
                        shown.append((values, text, prose))
            with self.subTest(corpus=name):
                self.assertEqual([], shown)


class ScrubDriversReadInLinearWorkTest(unittest.TestCase):
    """The flag, single-value and escape readers do a fixed amount of work per character."""

    def patterns(self, values: tuple[str, ...], *, prose: bool) -> Any:
        spellings = tuple(sorted(set().union(*map(value_scrub._spellings, values))))
        patterns = value_scrub._scrub_patterns(spellings, prose)
        assert patterns is not None
        return patterns

    def test_a_password_flag_run_is_read_in_linear_work(self) -> None:
        for values, unit in (
            (("FakeWxyz", " -pFakeWxyz"), " -pFakeWxyz"),
            (("FakeWxyz", ":-pFakeWxyz"), ":-pFakeWxyz"),
        ):
            for prose in (False, True):
                patterns = self.patterns(values, prose=prose)
                work = []
                for k in (2_000, 4_000):
                    counted = _CountedInner(patterns.inner)
                    value_scrub._mask_flags(
                        unit * k + ".py",
                        patterns.flag_starts,
                        counted,
                        patterns.after,
                        "\ufdd0",
                    )
                    work.append(counted.calls)
                with self.subTest(values=values, prose=prose):
                    self.assertGreater(work[0], 0)
                    self.assertLess(work[1], 2.2 * work[0], work)

    def test_the_flag_reader_masks_exactly_what_the_flag_regex_masked(self) -> None:
        rng = random.Random(5077)
        marker = redaction_patterns.SECRET_MARKER
        compared = 0
        cases = steps.sample(1_000, 300)
        # Every draw is made so the named one keeps its words. Draw 474 ends a flag value with
        # an escaped line break after a host name, which no draw of the first 300 does.
        for draw in range(1, 1_001):
            alphabet = rng.choice(("ab1:-p", "Fk9 -p", "ab:p-", "aP-p1", "\u00e9\u5bc6:a", "a!:"))
            values = ["".join(rng.choices(alphabet, k=rng.randint(4, 8))) for _ in range(2)]
            values.append(values[0] + rng.choice(("-p", ":", " -p", ":-p", "!")))
            text = "".join(
                rng.choice(("-p", " -p", ":-p", "-P", "", "x", ":", " ", "\\n-p", "\u00e9-p"))
                + rng.choice(values)
                + rng.choice(("", ":", ".py", " ", "x", "@h"))
                for _ in range(rng.randint(1, 8))
            )
            if draw > cases and draw != 474:
                continue
            spellings = tuple(sorted(set().union(*map(value_scrub._spellings, values))))
            alternation = value_scrub._trie_alternation(spellings)
            if not spellings or alternation is None:
                continue
            for prose in (False, True):
                patterns = value_scrub._scrub_patterns(spellings, prose)
                assert patterns is not None
                word = "A-Za-z0-9_"
                before = rf"(?:(?<![{word}./@+\-])|(?<=\\[abefnrtv]))"
                after = rf"(?![{word}@+\-]|[./][{word}/])" if prose else rf"(?![{word}./@+\-])"
                flag = re.compile(rf"{before}(-[pP])(?>(?:{alternation})+){after}")
                with self.subTest(values=values, text=text, prose=prose):
                    self.assertEqual(
                        flag.sub(lambda match: match[1] + marker, text),
                        value_scrub._mask_flags(
                            text, patterns.flag_starts, patterns.inner, patterns.after, marker
                        ),
                    )
                compared += 1
        self.assertGreater(compared, cases * 3 // 2)

    def test_a_chain_of_single_values_is_read_in_linear_work(self) -> None:
        for prose in (False, True):
            patterns = self.patterns(("FakeWxyz", "!FakeWxyz"), prose=prose)
            work = []
            for k in (2_000, 4_000):
                counted = _CountedInner(patterns.single)
                out = value_scrub._mask_singles(
                    " " + "!FakeWxyz" * k + " ",
                    patterns.single_starts,
                    counted,
                    "\ufdd0",
                )
                self.assertNotIn("Fake", out)
                work.append(counted.calls)
            with self.subTest(prose=prose):
                self.assertGreater(work[0], 0)
                self.assertLess(work[1], 2.2 * work[0], work)

    def test_a_chain_that_cannot_advance_ends_where_it_started(self) -> None:
        # A spelling that matched nothing would otherwise walk the same offset for ever.
        self.assertEqual(0, value_scrub._chain_ends("abc", re.compile(""))(0))

    def test_colour_codes_are_separated_from_the_text_in_linear_work(self) -> None:
        patterns = self.patterns(("FakeWxyz",), prose=False)
        longest = len("'FakeWxyz'")
        for unit, tail in (
            ("\x1b[1mFakeWxyz ", ""),
            ("\x1b[FakeWxyz\x1b[0m ", ""),
            ("\x1b[38;5;196m", "FakeWxyz"),
            ("\x1b[" + "1;" * 500 + "mFakeWxyz ", ""),
            ("\x9b31mFakeWxyz \x1bOA", ""),
        ):
            work = []
            for k in (2_000, 4_000):
                counted = _CountedInner(patterns.inner)
                value_scrub._separate_escapes(
                    unit * k + tail,
                    counted,
                    longest,
                    "\ufdd1",
                )
                work.append(counted.calls)
            with self.subTest(text=repr(unit[:12])):
                self.assertGreater(work[0], 0)
                self.assertLess(work[1], 2.2 * work[0], work)
                # However long an escape, only the offsets a spelling could cross from are read.
                self.assertLessEqual(work[1], 4_000 * 2 * longest, work)


class IndexedScrubMatchesRegexScrubTest(unittest.TestCase):
    """Finding long values by index masks exactly what the all-regex scrub masked."""

    ALPHABETS: ClassVar[tuple[str, ...]] = (
        "ab!:",
        "a!-p:",
        "Fk9 -p",
        "\u00e9a:!",
        "ab1_./@",
        "a:/@",
        "h:/@a",
        "u:@a/",
    )
    PIECES: ClassVar[tuple[str, ...]] = (
        "",
        ":",
        ".py",
        " ",
        "x",
        "@h",
        "-p",
        " -p",
        ":-p",
        "\\n",
        "\x1b[1m",
        "'",
        '"',
        "//",
        "http://u:",
        "u:",
    )

    def scrub_both_ways(
        self, text: str, values: list[str], *, prose: bool
    ) -> tuple[value_scrub.Scrubbed, value_scrub.Scrubbed, int]:
        built: list[Any] = []

        class Recording(value_scrub._LongIndex):
            def __init__(self, *args: Any) -> None:
                super().__init__(*args)
                built.append(self)

        results = []
        for threshold in (10**9, 3):
            value_scrub._scrub_patterns.cache_clear()
            with (
                mock.patch.object(value_scrub, "_LONG_SPELLING_MIN", threshold),
                mock.patch.object(value_scrub, "_LongIndex", Recording),
            ):
                results.append(value_scrub.scrub(text, values, prose=prose))
        value_scrub._scrub_patterns.cache_clear()
        return results[0], results[1], len(built)

    def test_userinfo_cannot_split_a_longer_echo(self) -> None:
        body = ("Aspen" + str(17)) * 5
        token = str(123) * 3 + ":" + body
        suffix = ("Briar" + str(26)) * 3
        for prefix, middle in (
            ("HOOK=https://u:", "@h.example/in/"),
            ("HOOK=https://", "@h.example/in/"),
            ("HOOK=https://h.example/", "/"),
            ("HOOK=", "@"),
            ("--token=https://u:", "@h.example/in/"),
        ):
            word = prefix + token + middle + suffix
            values = redaction_words.masked_values(["deploy", word])
            value = word.partition("=")[2]
            for echo in (value, body):
                text = "posting to " + echo + " ok"
                self.assertTrue(
                    check_results._scrubbed_tail(text, values)
                    == "posting to " + redaction_patterns.SECRET_MARKER + " ok"
                )
                for prose in (True, False):
                    short, indexed, _ = self.scrub_both_ways(text, values, prose=prose)
                    for result in (short, indexed):
                        self.assertTrue(result.complete)
                        self.assertTrue(
                            result.text == "posting to " + redaction_patterns.SECRET_MARKER + " ok"
                        )

    def test_the_indexed_scrub_masks_exactly_what_the_regex_scrub_masked(self) -> None:
        rng = random.Random(5080)
        compared = indexed = 0
        cases = steps.sample(3_000, 400)
        for _ in range(cases):
            alphabet = rng.choice(self.ALPHABETS)
            values = [
                "".join(rng.choices(alphabet, k=rng.randint(4, 8)))
                for _ in range(rng.randint(2, 4))
            ]
            if rng.random() < 0.5:
                values.append(values[0] + rng.choice(("!", ":", "-p", "ab")))
            parts = [*values, *(shlex.quote(value) for value in values), *self.PIECES]
            text = "".join(rng.choice(parts) for _ in range(rng.randint(1, 10)))
            for prose in (False, True):
                oracle, indexed_result, built = self.scrub_both_ways(text, values, prose=prose)
                with self.subTest(values=values, text=text, prose=prose):
                    self.assertEqual(oracle, indexed_result)
                compared += 1
                indexed += built
        self.assertGreater(compared, cases // 2)
        self.assertGreater(indexed, cases // 3)


class LongIndexTest(unittest.TestCase):
    """`_LongIndex` reports where a long spelling occurs without comparing it character by character."""

    @staticmethod
    def brute(text: str, spellings: tuple[str, ...], at: int) -> list[int]:
        return sorted((at + len(s) for s in spellings if text.startswith(s, at)), reverse=True)

    def test_the_index_finds_exactly_what_startswith_finds(self) -> None:
        rng = random.Random(5080)
        for _ in range(2_000):
            spellings = tuple(
                {
                    "".join(rng.choices("ab!:", k=rng.randint(4, 12)))
                    for _ in range(rng.randint(1, 4))
                }
            )
            text = "".join(rng.choices("ab!:", k=rng.randint(0, 40)))
            index = value_scrub._LongIndex(text, spellings, 3)
            for at in range(len(text) + 1):
                with self.subTest(spellings=spellings, text=text, at=at):
                    self.assertEqual(self.brute(text, spellings, at), list(index.ends(at)))

    def test_a_text_with_no_candidate_offset_builds_no_hash_array(self) -> None:
        index = value_scrub._LongIndex("z" * 500, ("abcdefgh", "abcdxxxx"), 4)
        self.assertTrue(all(index.ends(at) == () for at in range(501)))
        self.assertEqual(0, index.steps)

    def test_a_forced_collision_over_masks_and_never_misses(self) -> None:
        rng = random.Random(7)
        with mock.patch.object(value_scrub, "_HASH_MOD", 101):
            for _ in range(300):
                spellings = tuple(
                    {"".join(rng.choices("ab", k=rng.randint(4, 9))) for _ in range(3)}
                )
                text = "".join(rng.choices("ab", k=30))
                index = value_scrub._LongIndex(text, spellings, 3)
                for at in range(len(text) + 1):
                    self.assertLessEqual(set(self.brute(text, spellings, at)), set(index.ends(at)))


class LongValueScrubTest(unittest.TestCase):
    """One very long masked value costs work linear in the text, whatever its length."""

    # Measures CPU bounds for long credential scrubs.
    REAL_TIME_TESTS = True

    SHAPES: ClassVar[dict[str, Any]] = {
        "recipe": (lambda m: "!" * m + "x", lambda m: "!" * m),
        "userinfo": (lambda m: "a:" * m + "x", lambda m: "a:" * (2 * m)),
        "flag": (lambda m: "!" * m + "x", lambda m: "z -p" + "!" * m),
    }

    def setUp(self) -> None:
        # These texts only nearly hold the value, so the scrub's early stop would skip what this
        # class measures. One other value in the text is enough to run it all.
        early = mock.patch.object(value_scrub, "_LOOKED_FOR_FIRST", 0)
        early.start()
        self.addCleanup(early.stop)

    def steps(self, shape: str, m: int) -> int:
        value, text = (build(m) for build in self.SHAPES[shape])
        built: list[Any] = []

        class Recording(value_scrub._LongIndex):
            def __init__(self, *args: Any) -> None:
                super().__init__(*args)
                built.append(self)

        value_scrub._scrub_patterns.cache_clear()
        with mock.patch.object(value_scrub, "_LongIndex", Recording):
            value_scrub.scrub(text, [value])
        value_scrub._scrub_patterns.cache_clear()
        return sum(index.steps for index in built)

    def test_a_scrub_of_one_long_value_is_linear_in_the_text(self) -> None:
        for shape in self.SHAPES:
            work = [self.steps(shape, m) for m in (8_000, 16_000)]
            with self.subTest(shape=shape):
                self.assertGreater(work[0], 0)
                self.assertLess(work[1], 2.2 * work[0], work)

    def test_a_userinfo_shape_of_one_long_value_scrubs_quickly(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        value, text = "a:" * 30_000 + "x", "a:" * 60_000
        value_scrub.scrub_values("warm", [value])
        started = time.process_time()
        value_scrub.scrub(text, [value])
        # 0.35 s here and about 1 s on a slow runner; the regex took 7.4 s.
        self.assertLess(time.process_time() - started, 3.0)

    def test_a_run_of_touching_long_values_builds_a_fixed_number_of_indexes(self) -> None:
        values = [f"V{i:03d}" + "x" * 70 for i in range(500)]
        text = "pre " + "".join(values) + " post"
        built: list[Any] = []

        class Recording(value_scrub._LongIndex):
            def __init__(self, *args: Any) -> None:
                super().__init__(*args)
                built.append(self)

        value_scrub._scrub_patterns.cache_clear()
        with mock.patch.object(value_scrub, "_LongIndex", Recording):
            result = value_scrub.scrub(text, values)
        value_scrub._scrub_patterns.cache_clear()
        self.assertNotIn("xxxx", result.text)
        self.assertLess(len(built), 40, len(built))

    def test_the_recipe_scrubs_120_thousand_characters_quickly(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        value, text = "!" * 120_000 + "x", "!" * 120_000
        value_scrub.scrub_values("warm", [value])
        started = time.process_time()
        value_scrub.scrub(text, [value])
        # 0.42 s here and 1.2 s on a slow runner; the regex took 14 s.
        self.assertLess(time.process_time() - started, 5.0)


class MaskCommandTest(unittest.TestCase):
    def test_guard_enclosing_assignment_and_adjacent_values(self) -> None:
        first = "Clove" + str(61)
        second = ("Thyme" + str(25)) * 5
        vendor = "hf" + "_" + second
        joined = first + "/" + vendor
        for words in (["run", "FOO=" + joined], ["cmd", "--password", joined]):
            self.assertFalse(first in " ".join(redaction_words.mask_words(words)))
            values = redaction_words.masked_values(words)
            for echoed in (joined, second, joined + second):
                self.assertFalse(first in value_scrub.scrub_values(echoed, values))
                self.assertFalse(second in value_scrub.scrub_values(echoed, values))
        self.assertTrue(redaction_words.mask_words([vendor], prose=True) == [vendor])

    def test_the_string_masker_that_split_on_whitespace_is_gone(self) -> None:  # V9
        # It leaked a quoted value's tail; the check line masks shell words.
        self.assertFalse(hasattr(records, "mask_command"))

    """The credential forms a shape filter cannot recognise, masked in a command line.

    DEC-23 item 5: a short password matches no credential shape, so a check's
    command line is masked by FORM before `redact_clip` runs over it. Every
    value here is synthetic; what matters is that it never survives.
    """

    VALUE = "hunter2x"

    def test_an_environment_assignment_keeps_its_name_and_loses_its_value(self) -> None:
        masked = mask(f"PGPASSWORD={self.VALUE} psql -h db pytest")
        self.assertNotIn(self.VALUE, masked)
        self.assertIn("PGPASSWORD=", masked)

    def test_a_password_flag_in_every_spelling_loses_its_value(self) -> None:
        for line in (
            f"mysql -p {self.VALUE} -e 'select 1'",
            f"mysql -p{self.VALUE} -e 'select 1'",
            f"tool --password {self.VALUE} run",
            f"tool --password={self.VALUE} run",
        ):
            with self.subTest(line=line):
                self.assertNotIn(self.VALUE, mask(line))

    def test_a_url_with_a_user_and_password_keeps_the_user_and_loses_the_password(self) -> None:
        for line in (
            f"pytest --db postgres://app:{self.VALUE}@localhost/test",
            f"pytest --db app:{self.VALUE}@localhost:5432",
        ):
            with self.subTest(line=line):
                masked = mask(line)
                self.assertNotIn(self.VALUE, masked)
                self.assertIn("app:", masked)

    def test_a_password_holding_whitespace_is_masked_to_the_last_at(self) -> None:
        # DRC-4703: the password ran `\S*`, so a space inside one shell word
        # stopped it short of the `@` and the whole password was published.
        for word in (
            "app:EXAMPLEaa EXAMPLEbb@db",
            "postgres://app:EXAMPLEaa EXAMPLEbb@db/x",
            "postgres://u:EXAMPLEaa b@EXAMPLEbb@h",
            "app:EXAMPLEaa\tEXAMPLEbb@db",
        ):
            with self.subTest(word=word[:12]):
                (masked,) = redaction_words.mask_words([word])
                self.assertNotIn("EXAMPLEaa", masked)
                self.assertNotIn("EXAMPLEbb", masked)
                self.assertIn("app:" if "app" in word else "u:", masked)

    def test_the_userinfo_mask_keeps_the_user_and_the_host(self) -> None:
        self.assertEqual(
            ["app:\u2026REDACTED@db"], redaction_words.mask_words(["app:EXAMPLEaa@db"])
        )

    def test_curl_user_flags_keep_the_user_and_lose_the_password(self) -> None:
        for line in (
            "curl -u alice:FakePass99 https://api.example.com",
            "curl --user alice:FakePass99 https://api.example.com",
            "curl --user=alice:FakePass99 https://api.example.com",
            "curl -ualice:FakePass99 https://api.example.com",
        ):
            with self.subTest(line=line):
                masked = mask(line)
                self.assertNotIn("FakePass99", masked)
                self.assertIn("alice", masked)
                self.assertIn("https://api.example.com", masked)

    def test_a_user_flag_without_a_password_and_git_push_u_read_as_typed(self) -> None:
        for line in ("curl -u alice https://x.example", "git push -u origin main"):
            with self.subTest(line=line):
                self.assertEqual(line, mask(line))

    def test_a_cookie_or_vendor_key_header_loses_its_value(self) -> None:
        for line in (
            "curl -H 'Cookie: session=FakeSession99' https://x.example",
            "curl -H 'DD-API-KEY: 0123456789abcdef0123456789abcdef' https://x.example",
            "curl -H 'X-Auth-Token: FakeTok99' https://x.example",
            "curl --cookie 'session=FakeSession99' https://x.example",
        ):
            with self.subTest(line=line):
                masked = mask(line)
                for leaked in ("FakeSession99", "0123456789abcdef", "FakeTok99"):
                    self.assertNotIn(leaked, masked)
                self.assertIn("https://x.example", masked)

    def test_a_header_name_standing_alone_masks_the_words_after_it(self) -> None:
        masked = mask("git -c http.extraheader=AUTHORIZATION: basic FakeB64Value99 fetch origin")
        self.assertNotIn("FakeB64Value99", masked)
        self.assertIn("basic", masked)
        self.assertTrue(masked.endswith("fetch origin"))
        masked = mask("git -c 'http.extraheader=AUTHORIZATION: basic FakeB64Value99' fetch")
        self.assertNotIn("FakeB64Value99", masked)

    def test_redis_cli_password_flag_is_masked_only_for_redis_cli(self) -> None:
        self.assertNotIn("FakePass99", mask("redis-cli -a FakePass99 ping"))
        self.assertNotIn("FakePass99", mask("redis-cli --pass FakePass99 ping"))
        self.assertEqual("ls -a /tmp", mask("ls -a /tmp"))

    def test_vault_login_masks_the_token_word(self) -> None:
        masked = mask("vault login hvs.FakeVaultToken99")
        self.assertNotIn("FakeVaultToken99", masked)
        self.assertTrue(masked.startswith("vault login "))
        self.assertEqual("vault login -method=userpass", mask("vault login -method=userpass"))
        self.assertEqual("vault status", mask("vault status"))

    def test_aws_configure_set_masks_a_secret_value_and_keeps_a_region(self) -> None:
        masked = mask("aws configure set aws_secret_access_key FakeSecretValue99")
        self.assertNotIn("FakeSecretValue99", masked)
        self.assertIn("aws_secret_access_key", masked)
        self.assertNotIn("FakeToken99", mask("aws configure set aws_session_token FakeToken99"))
        region = "aws configure set region us-east-1"
        self.assertEqual(region, mask(region))

    def test_the_values_a_new_form_masks_are_reported_for_the_tail_scrub(self) -> None:
        words = shlex.split("curl -u alice:FakePass99 --cookie sid=FakeSid99 https://x.example")
        self.assertEqual(
            {"FakePass99", "sid=FakeSid99", "FakeSid99"}, set(redaction_words.masked_values(words))
        )

    def test_curl_user_in_a_cluster_of_short_flags_is_masked(self) -> None:
        for flags in ("-sSu", "-su", "-vu", "-fsSLu"):
            with self.subTest(flags=flags):
                masked = mask(f"curl {flags} alice:FakePass99 https://x.example")
                self.assertNotIn("FakePass99", masked)
                self.assertIn("alice", masked)

    def test_a_user_flag_is_a_password_only_for_an_http_client(self) -> None:
        for line in (
            "tar -su alice:data x.tar",
            "docker run --rm -u 1000:1000 img pytest -q",
            "git push origin -u HEAD:main",
            "id -u 1000:1000",
        ):
            with self.subTest(line=line):
                self.assertEqual(line, mask(line))
                self.assertEqual([], redaction_words.masked_values(shlex.split(line)))

    def test_a_flag_that_only_resembles_a_credential_key_is_left_alone(self) -> None:
        for line in (
            "llm --max-tokens=4096 --tokenizer=gpt2 run",
            "app --password-file=/etc/app/pw run",
            "app --secrets-dir=/run/secrets run",
        ):
            with self.subTest(line=line):
                self.assertEqual(line, mask(line))
                self.assertEqual([], redaction_words.masked_values(shlex.split(line)))

    def test_a_jvm_or_spring_property_that_names_a_credential_is_masked(self) -> None:
        for line in (
            "java -Dspring.datasource.password=FakePass99 -jar app.jar",
            "java -jar app.jar --spring.datasource.password=FakePass99",
        ):
            with self.subTest(line=line):
                self.assertNotIn("FakePass99", mask(line))

    def test_a_dotted_config_key_that_names_a_credential_is_masked(self) -> None:
        for line in (
            "git -c http.extraheader=AUTHORIZATION:basicFakeHex99 fetch",
            "git -c 'http.https://github.com/.extraheader=AUTHORIZATION: basic FakeHex99' fetch",
            "tool -c app.password=FakePass99 run",
        ):
            with self.subTest(line=line):
                masked = mask(line)
                self.assertNotIn("FakeHex99", masked)
                self.assertNotIn("FakePass99", masked)
                self.assertNotIn("basicFakeHex99", masked)

    def test_every_vendor_header_name_loses_its_value(self) -> None:
        for name in (
            "X-Vault-Token",
            "Private-Token",
            "X-GitLab-Token",
            "X-Amz-Security-Token",
            "X-Consul-Token",
            "DD-APPLICATION-KEY",
            "Ocp-Apim-Subscription-Key",
            "x-functions-key",
        ):
            with self.subTest(name=name):
                masked = mask(f"curl -H '{name}: hvs.FakeValue99' https://x.example")
                self.assertNotIn("FakeValue99", masked)
                self.assertIn("https://x.example", masked)

    def test_a_header_joined_to_its_flag_loses_its_value(self) -> None:
        for line in (
            "curl --header='Authorization: Bearer FakeHex99' https://x.example",
            "curl -H'Authorization: Bearer FakeHex99' https://x.example",
            "wget --header='Cookie: sid=FakeHex99' https://x.example",
        ):
            with self.subTest(line=line):
                self.assertNotIn("FakeHex99", mask(line))

    def test_a_header_name_in_an_argument_is_not_a_header(self) -> None:
        words = shlex.split("grep -n 'Authorization:' server.log")
        self.assertEqual(words, redaction_words.mask_words(words))
        self.assertEqual([], redaction_words.masked_values(words))
        self.assertEqual("echo cookie: yes done", mask("echo cookie: yes done"))

    def test_redis_cli_is_found_behind_a_container_and_in_its_joined_forms(self) -> None:
        for line in (
            "docker exec c redis-cli -a FakePass99",
            "redis-cli -aFakePass99 ping",
            "redis-cli --pass=FakePass99 ping",
            "rtk redis-cli -a FakePass99 ping",
        ):
            with self.subTest(line=line):
                self.assertNotIn("FakePass99", mask(line))

    def test_the_git_scoped_extraheader_in_a_github_actions_form_is_masked(self) -> None:
        line = "git -c 'http.https://github.com/.extraheader=AUTHORIZATION: basic FAKEHEX99' fetch"
        self.assertNotIn("FAKEHEX99", mask(line))

    def test_httpie_user_flag_is_masked(self) -> None:
        masked = mask("http -a bob:FakePass99 https://x.example")
        self.assertNotIn("FakePass99", masked)
        self.assertIn("bob", masked)

    def test_the_rtk_prefix_and_other_wrappers_do_not_hide_the_program(self) -> None:
        for line in (
            "rtk vault login hvs.FakeFake99",
            "rtk proxy aws configure set aws_secret_access_key FakeFake99",
            "rtk bypass aws configure set aws_secret_access_key FakeFake99",
            "rtk bypass vault login hvs.FakeFake99",
            "sudo -u bob vault login hvs.FakeFake99",
            "env -i vault login hvs.FakeFake99",
            "uv run vault login hvs.FakeFake99",
            "rtk curl -u alice:FakeFake99 https://x.example",
        ):
            with self.subTest(line=line):
                self.assertNotIn("FakeFake99", mask(line))
                self.assertTrue(
                    any("FakeFake99" in v for v in redaction_words.masked_values(shlex.split(line)))
                )

    def test_aws_configure_set_reads_past_a_profile_flag(self) -> None:
        for line in (
            "aws configure set --profile p aws_secret_access_key FakeFake99",
            "aws --profile p configure set aws_secret_access_key FakeFake99",
            "aws configure set aws_secret_access_key FakeFake99 --profile p",
            "aws configure set profile.p.aws_secret_access_key FakeFake99",
        ):
            with self.subTest(line=line):
                masked = mask(line)
                self.assertNotIn("FakeFake99", masked)
                self.assertIn("aws_secret_access_key", masked)

    def test_aws_configure_set_masks_a_base64_value_with_an_equals_sign(self) -> None:
        self.assertNotIn(
            "FakeFake99", mask("aws configure set aws_secret_access_key FakeFake99/+aa==")
        )

    def test_vault_login_skips_the_value_of_an_address_flag(self) -> None:
        masked = mask("vault login -address http://vault.example hvs.FakeFake99")
        self.assertNotIn("FakeFake99", masked)
        self.assertIn("http://vault.example", masked)

    def test_a_bare_cookie_value_is_reported_beside_the_pair(self) -> None:
        words = shlex.split("curl -H 'Cookie: session=FakeSession99; theme=FakeDark77' x")
        values = redaction_words.masked_values(words)
        self.assertIn("FakeSession99", values)
        self.assertIn("FakeDark77", values)

    def test_a_prose_sentence_keeps_the_words_after_a_header_like_name(self) -> None:
        for text in (
            "Fix the password: handling in the login flow",
            "the Set-Cookie: header is missing on logout",
            "send the Cookie: header with every request",
        ):
            with self.subTest(text=text):
                self.assertEqual(text, redaction_prose.mask_prose(text))

    def test_the_prose_path_still_masks_an_authorization_value(self) -> None:
        self.assertNotIn(
            "FakeTok99", redaction_prose.mask_prose("send Authorization: Bearer FakeTok99 to it")
        )

    def test_a_pytest_plugin_flag_shows_only_for_pytest_and_only_as_no_identifier(self) -> None:
        pytest_line = ["python", "-m", "pytest", "-p", "no:cacheprovider", "-p", "myplugin"]
        self.assertEqual(
            ["python", "-m", "pytest", "-p", "no:cacheprovider", "-p", "\u2026REDACTED"],
            redaction_words.mask_words(pytest_line, pytest=True),
        )
        self.assertEqual(
            ["pytest", "-pno:randomly", "-p\u2026REDACTED", "-p", "\u2026REDACTED"],
            redaction_words.mask_words(
                ["pytest", "-pno:randomly", "-pno:", "-p", "no:a b"], pytest=True
            ),
        )
        self.assertNotIn(
            "no:cacheprovider",
            " ".join(redaction_words.mask_words(["pytest", "-P", "no:cacheprovider"], pytest=True)),
        )
        self.assertNotIn(
            "no:cacheprovider",
            " ".join(redaction_words.mask_words(["mysql", "-p", "no:cacheprovider"])),
        )

    def test_a_mysql_password_flag_stays_masked(self) -> None:
        self.assertNotIn("secret", " ".join(redaction_words.mask_words(["mysql", "-p", "secret"])))

    def test_the_tail_scrub_keeps_the_plain_plugin_flag_mask(self) -> None:
        self.assertEqual(
            ["no:cacheprovider"],
            redaction_words.masked_values(["pytest", "-p", "no:cacheprovider"]),
        )

    def test_a_command_with_nothing_to_mask_reads_as_it_was_typed(self) -> None:
        line = "python3 -m pytest tests/test_retry.py -q 2>&1 | tail -20"
        self.assertEqual(line, mask(line))


class MoreSecretFormsTest(unittest.TestCase):
    """Value flags, prefixes and inline scripts a command line can carry a credential in.

    Every value is synthetic. Each form masks its value in the equals and the space spelling
    and leaves the ordinary words beside it readable.
    """

    VALUE = "FakePass99"

    def test_each_value_flag_masks_its_value_in_both_spellings(self) -> None:
        for flag in ("--secret-string", "--passphrase", "--pass", "--pwd", "--credentials"):
            for line in (f"tool {flag} {self.VALUE} run", f"tool {flag}={self.VALUE} run"):
                with self.subTest(line=line):
                    masked = mask(line)
                    self.assertNotIn(self.VALUE, masked)
                    self.assertTrue(masked.startswith(f"tool {flag}"))
                    self.assertTrue(masked.endswith("run"))

    def test_a_kubectl_literal_keeps_its_key_and_loses_its_value(self) -> None:
        for line in (
            f"kubectl create secret generic db --from-literal db-pass={self.VALUE}",
            f"kubectl create secret generic db --from-literal=db-pass={self.VALUE}",
        ):
            with self.subTest(line=line):
                masked = mask(line)
                self.assertNotIn(self.VALUE, masked)
                self.assertIn("db-pass=", masked)
        self.assertNotIn(
            self.VALUE, mask(f"kubectl create secret generic db --from-literal {self.VALUE}")
        )

    def test_an_aws_value_flag_is_masked_only_for_aws(self) -> None:
        for line in (
            f"aws ssm put-parameter --name /app/db --value {self.VALUE} --type SecureString",
            f"aws ssm put-parameter --name /app/db --value={self.VALUE} --type SecureString",
            f"aws secretsmanager put-secret-value --secret-id s --secret-string {self.VALUE}",
        ):
            with self.subTest(line=line):
                masked = mask(line)
                self.assertNotIn(self.VALUE, masked)
                if "/app/db" in line:
                    self.assertIn("/app/db", masked)
        self.assertEqual("grep --value shown file", mask("grep --value shown file"))
        for line in (
            "aws cloudwatch put-metric-data --metric-name m --value 1",
            "aws cloudwatch put-metric-data --metric-name m --value=1",
        ):
            self.assertEqual(line, mask(line))

    def test_a_pass_prefix_is_a_value_only_where_openssl_takes_one(self) -> None:
        words = ["git", "commit", "-m", "pass: ok"]
        self.assertEqual(words, redaction_words.mask_words(words))
        self.assertNotIn(self.VALUE, mask(f"openssl enc -pass pass:{self.VALUE}"))

    def test_a_gh_secret_body_is_masked_in_its_joined_short_forms(self) -> None:
        for line in (
            f"gh secret set NAME -b{self.VALUE}",
            f"gh secret set NAME -b={self.VALUE}",
            f"gh secret set NAME --body={self.VALUE}",
        ):
            with self.subTest(line=line):
                self.assertNotIn(self.VALUE, mask(line))

    def test_an_npm_auth_token_line_is_masked_in_every_spelling(self) -> None:
        for line in (
            f"npm config set //registry.example.com/:_authToken {self.VALUE}",
            f"npm config set //registry.example.com/:_authToken={self.VALUE}",
            f"echo //registry.example.com/:_authToken={self.VALUE}",
            f"echo _authToken={self.VALUE}",
        ):
            with self.subTest(line=line):
                self.assertNotIn(self.VALUE, mask(line))

    def test_an_npm_auth_or_password_key_is_masked_like_the_auth_token(self) -> None:
        for line in (
            f"npm config set _auth {self.VALUE}",
            f"npm config set _auth={self.VALUE}",
            f"npm config set //registry.example.com/:_auth {self.VALUE}",
            f"npm config set //registry.example.com/:_password {self.VALUE}",
            f"npm config set //registry.example.com/:_password={self.VALUE}",
            f"npm publish --_auth={self.VALUE}",
            f"npm publish --_auth {self.VALUE}",
            f"echo _auth={self.VALUE}",
            f"echo //registry.example.com/:_auth={self.VALUE}",
            f"echo //registry.example.com/:_password={self.VALUE}",
        ):
            with self.subTest(line=line):
                self.assertNotIn(self.VALUE, mask(line))

    def test_gh_secret_set_masks_its_body_and_a_pr_body_stays_readable(self) -> None:
        for line in (
            f"gh secret set API_KEY --body {self.VALUE}",
            f"gh secret set API_KEY --body={self.VALUE}",
            f"gh secret set API_KEY -b {self.VALUE}",
        ):
            with self.subTest(line=line):
                masked = mask(line)
                self.assertNotIn(self.VALUE, masked)
                self.assertIn("API_KEY", masked)
        self.assertEqual("gh pr create --body notes", mask("gh pr create --body notes"))

    def test_ldap_and_ssh_keygen_flags_mask_their_value(self) -> None:
        for line in (
            f"ldapsearch -x -D admin -w {self.VALUE} -b base",
            f"ldapsearch -x -D admin -w{self.VALUE} -b base",
            f"ssh-keygen -t ed25519 -N {self.VALUE} -f key",
            f"ssh-keygen -t ed25519 -N{self.VALUE} -f key",
        ):
            with self.subTest(line=line):
                masked = mask(line)
                self.assertNotIn(self.VALUE, masked)
                self.assertTrue(masked.endswith(("base", "key")))
        self.assertEqual("ls -w 80", mask("ls -w 80"))

    def test_an_openssl_pass_prefix_is_masked_and_a_file_or_env_source_is_not(self) -> None:
        for line in (
            f"openssl enc -aes256 -passin pass:{self.VALUE} -in a",
            f"openssl enc -aes256 -passout pass:{self.VALUE} -in a",
            f"openssl enc -aes256 -pass pass:{self.VALUE} -in a",
        ):
            with self.subTest(line=line):
                masked = mask(line)
                self.assertNotIn(self.VALUE, masked)
                self.assertIn("pass:", masked)
        self.assertIn("env:PW", mask("openssl enc -passin env:PW -in a"))

    def test_cargo_login_masks_its_token_past_its_own_flags(self) -> None:
        for line in (
            f"cargo login {self.VALUE}",
            f"cargo login --registry mine {self.VALUE}",
        ):
            with self.subTest(line=line):
                masked = mask(line)
                self.assertNotIn(self.VALUE, masked)
                self.assertTrue(masked.startswith("cargo login"))
        self.assertEqual("cargo build --release", mask("cargo build --release"))

    def test_ordinary_words_that_resemble_the_forms_stay_readable(self) -> None:
        for line in (
            "pytest --max-tokens=4096",
            "docker run -u 1000:1000 img",
            "jest --pass-with-no-tests",
            "pytest -p no:cacheprovider",
            "tool --password-store=basic run",
            "tool --passphrase-file /x run",
            "cargo login",
        ):
            with self.subTest(line=line):
                words = shlex.split(line)
                masked = redaction_words.mask_words(words, pytest=line.startswith("pytest"))
                self.assertEqual(words, masked)


class OutputSecretShapesTest(unittest.TestCase):
    """Credentials a command's output prints, which carry no vendor prefix of their own.

    Every value is obviously fake. Each shape has its own test, so a regression
    names the shape it lost.
    """

    # Measures thread CPU bounds for signature scanning.
    REAL_TIME_TESTS = True

    MARK = redaction_patterns.SECRET_MARKER

    def test_a_gcloud_access_token_is_redacted(self) -> None:
        token = "ya29." + "FAKEFAKEFAKE" * 8
        out = rows.redact_secrets(f"$ gcloud auth print-access-token\n{token}\ndone")
        self.assertNotIn("FAKEFAKE", out)
        self.assertIn("ya29." + self.MARK, out)
        self.assertIn("done", out)

    def test_an_aws_secret_string_value_is_redacted_keeping_the_name(self) -> None:
        line = (
            '{"ARN": "arn:aws:secretsmanager:us-east-1:1:secret:db", "SecretString": "FakePass99"}'
        )
        out = rows.redact_secrets(line)
        self.assertNotIn("FakePass99", out)
        self.assertIn('"SecretString": "' + self.MARK + '"', out)
        self.assertIn("arn:aws:secretsmanager", out)

    def test_an_aws_secret_string_holding_escaped_json_is_redacted_whole(self) -> None:
        line = r'"SecretString": "{\"username\":\"app\",\"password\":\"FakePass99\"}"'
        out = rows.redact_secrets(line)
        for leaked in ("FakePass99", "username", "app"):
            self.assertNotIn(leaked, out)

    def test_a_netrc_password_line_is_redacted(self) -> None:
        for text in (
            "machine example.com login bob password FakePass99",
            "machine example.com\n  login bob\n  password FakePass99\n",
            "default login bob password FakePass99",
        ):
            with self.subTest(text=text[:20]):
                out = rows.redact_secrets(text)
                self.assertNotIn("FakePass99", out)
                self.assertIn("password", out)
                self.assertIn("bob", out)

    def test_a_passphrase_environment_line_is_redacted(self) -> None:
        for line in (
            "MY_PASSPHRASE=FakePass99",
            "GPG_PASSPHRASE: FakePass99",
            "passphrase=FakePass99",
        ):
            with self.subTest(line=line):
                out = rows.redact_secrets(line)
                self.assertNotIn("FakePass99", out)
                self.assertIn("PASSPHRASE".lower(), out.lower())

    def test_a_presigned_url_signature_is_redacted(self) -> None:
        for name in ("X-Amz-Signature", "sig", "Signature", "X-Amz-Security-Token"):
            url = f"https://bucket.example.com/key?X-Amz-Expires=60&{name}=abcdef0123456789FAKE&x=1"
            with self.subTest(name=name):
                out = rows.redact_secrets(url)
                self.assertNotIn("abcdef0123456789FAKE", out)
                self.assertIn(f"{name}={self.MARK}", out)
                self.assertIn("&x=1", out)
                self.assertIn("X-Amz-Expires=60", out)

    def test_a_netrc_value_in_quotes_or_after_default_is_redacted(self) -> None:
        for text in (
            "default password FakePw99",
            "machine example.com login bob password 'Fake Pass 99'",
            'machine example.com login bob password "Fake Pass 99"',
        ):
            with self.subTest(text=text):
                out = rows.redact_secrets(text)
                for leaked in ("FakePw99", "Pass 99", "Fake Pass"):
                    self.assertNotIn(leaked, out)

    def test_a_secret_string_longer_than_the_old_window_is_redacted(self) -> None:
        for quote in ('"', "'"):
            body = "FakePass99" * 500
            out = rows.redact_secrets(f"{{'SecretString': {quote}{body}{quote}}}")
            with self.subTest(quote=quote):
                self.assertNotIn("FakePass99", out)

    def test_an_unclosed_secret_string_is_redacted_to_the_end(self) -> None:
        out = rows.redact_secrets('"SecretString": "' + "FakePass99" * 600)
        self.assertNotIn("FakePass99", out)

    def test_an_unclosed_secret_string_masks_only_to_the_end_of_its_line(self) -> None:
        out = rows.redact_secrets('"SecretString": "FakePass99\nnext line stays')
        self.assertNotIn("FakePass99", out)
        self.assertIn("next line stays", out)

    def test_a_long_run_after_a_signature_name_is_not_quadratic(self) -> None:
        text = "?sig=" + "a" * 100_000
        start = time.thread_time()
        rows.redact_secrets(text)
        self.assertLess(time.thread_time() - start, 5.0)

    def test_a_secret_string_past_the_old_bound_is_redacted_whole(self) -> None:
        for tail in ('" tail', "\nnext line", ""):
            body = "FakePass99" * 7_000
            out = rows.redact_secrets('"SecretString": "' + body + tail)
            with self.subTest(tail=tail):
                self.assertNotIn("FakePass99", out)

    def test_repeated_signature_starts_are_not_quadratic(self) -> None:
        for filler in ("aaaaa", ".", ":", "=", "?", "a.", ":a"):
            for name in ("?sig=", "?x-amz-signature="):
                text = (name + filler) * (20_000 // (len(name) + len(filler)))
                start = time.thread_time()
                rows.redact_secrets(text)
                with self.subTest(name=name, filler=filler):
                    self.assertLess(time.thread_time() - start, 2.0)

    def test_a_signature_behind_an_escaped_ampersand_is_redacted(self) -> None:
        for url in (
            "https://b.example.com/k?a=1&amp;sig=abcdef123456",
            "https://b.example.com/k?a=1\\u0026sig=abcdef123456",
        ):
            with self.subTest(url=url):
                self.assertNotIn("abcdef123456", rows.redact_secrets(url))

    def test_sentences_that_open_like_a_shape_are_left_alone(self) -> None:
        for line in (
            "login page password reset link sent",
            "machine learning password manager review",
            "the default password reset flow",
            "see https://example.com/docs?sig=overview for details",
            "see https://example.com/docs?sig=handler_function_name for details",
        ):
            with self.subTest(line=line):
                self.assertEqual(line, rows.redact_secrets(line))

    def test_ordinary_runner_output_is_left_alone(self) -> None:
        for line in (
            "14 passed in 1.97s",
            "All checks passed!",
            "Coverage gate passed",
            "src/compass_runtime/records.py:560: ok",
            "commit 6f852892b0c1d2e3f4a5b6c7d8e9f00112233445",
            "a password reset email was sent",
            "login failed for machine and the password prompt",
            "def sig(): pass",
            "see https://example.com/docs?page=2&sort=name",
            "inspect.signature=None",
            "passphrase prompt shown",
        ):
            with self.subTest(line=line):
                self.assertEqual(line, rows.redact_secrets(line))


class CutTextTest(unittest.TestCase):
    """`cut_text` steps back over a redaction's kept prefix and no further."""

    # Synthetic: a run of one letter in the Anthropic shape, never a real key.
    KEY = "sk-ant-api03-" + "B" * 90

    def test_a_question_glued_to_a_key_keeps_its_text(self) -> None:
        # Stepping back over every token character cut this to the mark alone.
        shown, cut = records.cut_text("y" * 1995 + "_" + self.KEY, 2000, 32_768)
        self.assertTrue(cut)
        self.assertLessEqual(len(shown), 2000)
        self.assertGreaterEqual(len(shown), 1980)
        self.assertTrue(shown.startswith("y" * 1980))
        self.assertNotIn("sk-", shown)

    def test_options_that_differ_early_stay_distinct(self) -> None:
        first, _ = records.cut_text("Use cfg_" + "q" * 225 + "_" + self.KEY, 240, 32_768)
        second, _ = records.cut_text("Use cfg_" + "r" * 225 + "_" + self.KEY, 240, 32_768)
        self.assertNotEqual(first, second)
        self.assertTrue(first.startswith("Use cfg_" + "q" * 200))
        self.assertLessEqual(len(first), 240)

    def test_clipping_anywhere_in_a_gcloud_marker_leaves_no_partial_prefix(self) -> None:
        raw = "ask " + "ya29." + "B" * 50 + " tail" * 20
        for cap in range(5, 19):
            with self.subTest(cap=cap):
                shown, cut = records.cut_text(raw, cap, 32_768)
                self.assertTrue(cut)
                self.assertEqual("ask…", shown)
                self.assertLessEqual(len(shown), cap)

    def test_the_kept_prefix_is_never_left_at_the_cut(self) -> None:
        for lead in range(220, 245):
            with self.subTest(lead=lead):
                shown, _ = records.cut_text("x" * lead + " " + self.KEY + " tail" * 20, 240, 32_768)
                self.assertLessEqual(len(shown), 240)
                self.assertFalse(shown.rstrip("\u2026").endswith(("sk", "sk-", "sk-an")))
                self.assertTrue(
                    redaction_patterns.SECRET_MARKER in shown or "sk-" not in shown, shown[-30:]
                )


class HiddenCredentialTimeTest(unittest.TestCase):
    def test_repeated_markup_role_lookups_have_bounded_work(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        visits = 0
        original = view._markup_spans

        def count(source: str) -> list[tuple[int, int]]:
            nonlocal visits
            visits += len(source)
            return original(source)

        for unit in (
            "<!---->rt_key=abc ",
            "<div>_key=abc ",
            "a->_key=abc ",
            "<td>sort_key</td><td>sort_key: <b>id</b></td> ",
            "<!>sort_key=name ",
        ):
            for clean in (rows.redact_secrets, redaction_prose.mask_prose):
                elapsed = []
                for size in (100_000, 200_000):
                    text = "<b>Start</b> " + unit * (size // len(unit))
                    visits = 0
                    with mock.patch.object(headers, "_markup_spans", count):
                        start = time.process_time()
                        shown = clean(text)
                        elapsed.append(time.process_time() - start)
                    self.assertLess(elapsed[-1], 4.0)
                    self.assertLessEqual(visits, 4 * len(text))
                    self.assertTrue(shown == redaction_patterns.SECRET_MARKER)
                self.assertLess(elapsed[1], 3 * elapsed[0] + 0.1)

    def test_readers_can_open_long_tagged_text_with_repeated_roles_promptly(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        # At 2,000 repeats the predecessor used 0.77 CPU seconds per surface.
        # Repeating a reverse tag scan per role took 2.9 seconds on the same Mac.
        unit = "<b>x" + "<" + ">sort_key=" + "Ab" + str(1) + "cdEf" + str(2) + " "
        for clean in (rows.redact_secrets, redaction_prose.mask_prose):
            with self.subTest(surface=clean.__name__):
                elapsed = []
                for count in (1000, 2000):
                    text = "Opening. " + unit * count
                    start = time.process_time()
                    shown = clean(text)
                    elapsed.append(time.process_time() - start)
                    self.assertTrue(shown == redaction_patterns.SECRET_MARKER)
                self.assertLess(elapsed[1], 2.0)
                self.assertLess(elapsed[1], 3 * elapsed[0] + 0.1)

    # Measures process CPU bounds for hostile hidden-character redaction.
    REAL_TIME_TESTS = True

    def test_readers_can_open_a_nested_login_with_many_backslashes_in_linear_time(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        elapsed = []
        for count in (100_000, 200_000):
            raw = "redis-cli x \"redis-cli -a '" + "\\" * count + 'y" && ls'
            start = time.process_time()
            redaction_words.masked_values(["sh", "-c", raw])
            elapsed.append(time.process_time() - start)
        # Rereading each run of backslashes from every place in it took over 4 seconds.
        self.assertLess(elapsed[1], 3.0)
        self.assertLess(elapsed[1], 3 * elapsed[0] + 0.1)

    def test_readers_can_open_dense_or_unfinished_markup_in_linear_time(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        for unit in ("<a title='", '<b title=">"><!-- <b> -->\u200b', "<a "):
            elapsed = []
            for count in (16000, 32000):
                raw = unit * count + "<code> Done."
                started = time.process_time()
                spans = view._markup_spans(raw)
                elapsed.append(time.process_time() - started)
                self.assertEqual((len(raw) - 12, len(raw) - 6), spans[-1])
            self.assertLess(elapsed[1], 4.0)
            self.assertLess(elapsed[1], 3 * elapsed[0] + 0.1)

    def test_a_million_hidden_prefix_characters_are_redacted_within_four_cpu_seconds(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        # One million characters; four CPU seconds leaves machine headroom without the old
        # per-boundary 512-character cued-name rescan (over nine seconds locally).
        body = "Z" * 36
        raw = ("\u200bghp_" * 200_000) + " " + "ghp_" + body
        started = time.process_time()
        shown = rows.redact_secrets(raw)
        elapsed = time.process_time() - started
        self.assertNotIn(body, shown)
        self.assertIn("ghp_…REDACTED", shown)
        self.assertLess(elapsed, 4.0)

    def test_repeated_github_prefixes_with_c1_controls_stay_within_four_cpu_seconds(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        body = "Q" * 36
        elapsed = []
        prefix = "gh" + "p_"
        for count in (100_000, 200_000):
            raw = (prefix + chr(0x85)) * count + " " + prefix + body
            started = time.process_time()
            shown = rows.safe_text(raw, len(raw))
            self.assertTrue(body not in shown and shown.endswith(redaction_patterns.SECRET_MARKER))
            elapsed.append(time.process_time() - started)
            self.assertLess(elapsed[-1], 4.0)
        self.assertLess(elapsed[1], elapsed[0] * 3 + 0.1)

    def test_repeated_pem_headers_are_hidden_within_four_cpu_seconds_and_scale_linearly(
        self,
    ) -> None:
        # 1.15 MB then 2.30 MB nightly.
        steps.linear(
            self,
            lambda count: "-----BEGIN PRIVATE KEY----------END " * count + "-----",
            rows.redact_secrets,
            small=200,
            big=32_000,
            once=1_000,
            seconds=4.0,
            # The PEM rescan stays inside C: each nested opener read to the closing line again.
            watch=(recognizers,),
            quick=(redaction_patterns._OVERLAP_PREFIX_RE,),
            check=lambda _, shown: self.assertEqual("-----BEGIN …REDACTED", shown),
        )

    def test_credentials_inside_long_preserved_words_and_prose_scale_linearly(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        credential = "ghp_" + "Q" * 36
        for kind in ("assignment name", "authorization prose"):
            with self.subTest(kind=kind):
                elapsed = []
                for count in (1_000, 2_000):
                    if kind == "assignment name":
                        raw = (
                            "A" * (40 * count)
                            + "_"
                            + credential * count
                            + "_TOKEN="
                            + "Synthetic"
                            + "Value123"
                        )
                    else:
                        raw = (
                            "Authorization: "
                            + "Z" * 24
                            + ' "hello '
                            + (credential + " hello ") * count
                            + '"'
                        )
                    started = time.process_time()
                    shown = rows.redact_secrets(raw)
                    elapsed.append(time.process_time() - started)
                    self.assertNotIn("Q" * 36, shown)
                # At most 160 KB; each view has a four-CPU-second bound, and doubling
                # must stay below 3x plus 0.1 CPU seconds (quadratic was 4x).
                self.assertLess(elapsed[1], 4.0)
                self.assertLess(elapsed[1], elapsed[0] * 3 + 0.1)

    def test_pathological_inputs_stay_linear(self) -> None:
        # Each of these is a shape that would turn a per-opener scan quadratic: unclosed comment
        # openers, a comment opener in front of a run of hints, a hint broken by a hidden character
        # tens of thousands of times. Quadratic at this size is minutes; linear measured under
        # 1.0 s for the slowest on a loaded laptop (2026-11-14), and a megabyte of each doubled
        # cleanly at 2 MB, the slowest 3.8 s against 1.6 s for the raw scan alone before.
        inputs: dict[str, Callable[[int], str]] = {
            "unclosed comment openers": lambda size: "<!--" * (size // 4),
            "closed empty comments": lambda size: "<!---->" * (size // 7),
            "one opener then hints": lambda size: "<!--" + "sk-ant-" * (size // 7),
            "invisible run": lambda size: "\u2060" * size,
            "hint then invisible": lambda size: ("sk-\u2060") * (size // 4),
            "cue then zero-width space": lambda size: ("token=\u200b") * (size // 7),
            "joined emoji": lambda size: ("\U0001f468\u200d") * (size // 2),
            "unclosed wbr": lambda size: "<wbr" * (size // 4),
        }
        for name, make in inputs.items():
            with self.subTest(name=name):
                steps.linear(
                    self,
                    make,
                    lambda text: (rows.redact_secrets(text), rows.safe_text(text, 140)),
                    small=4_000,
                    big=125_000,
                    # 4.0 s until 2027-01-01: slow CI runners took 4.0 to 4.2 s on linear scans.
                    seconds=4.5,
                    # Their steps do not grow, and an opener read again is a search inside C.
                    growth=steps.FLAT
                    if name in ("unclosed comment openers", "invisible run", "unclosed wbr")
                    else steps.GROWTH,
                    watch=(view,),
                )


class ScrubDriverTimeTest(unittest.TestCase):
    # Measures process CPU time for a long password-flag run.
    REAL_TIME_TESTS = True

    def test_a_password_flag_run_of_160_thousand_characters_scrubs_quickly(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        values = ["FakeWxyz", " -pFakeWxyz"]
        text = " -pFakeWxyz" * 14_545 + ".py"
        value_scrub.scrub_values("warm", values)
        started = time.process_time()
        value_scrub.scrub(text, values)
        self.assertLess(time.process_time() - started, 1.0)


class MaskCommandTimeTest(unittest.TestCase):
    # Measures thread CPU time for masking a long run of dots.
    REAL_TIME_TESTS = True

    def test_a_long_run_of_dots_in_one_word_returns_promptly(self) -> None:
        started = time.thread_time()
        self.assertEqual(["Loading" + "." * 60], redaction_words.mask_words(["Loading" + "." * 60]))
        masked = redaction_prose.mask_prose("please wait" + "." * 60 + " ok")
        self.assertIn("ok", masked)
        self.assertLess(time.thread_time() - started, 1.0)
        self.assertNotIn(
            "FakeB64Value99",
            mask("git -c http.https://github.com/.extraheader=FakeB64Value99 fetch"),
        )


class MoreSecretFormsTimeTest(unittest.TestCase):
    # Measures process CPU time for long credential flag forms.
    REAL_TIME_TESTS = True

    def test_every_new_form_stays_linear_on_a_hundred_thousand_characters(self) -> None:
        if sys.gettrace() is not None or "coverage" in sys.modules:
            self.skipTest("timed without a tracer only")
        run = "a" * 100_000
        for words in (
            ["tool", "--passphrase=" + run],
            ["npm", "config", "set", "//r/:_authToken=" + run],
            ["kubectl", "--from-literal=" + "k" * 50_000 + "=" + run],
            ["openssl", "-passin", "pass:" + run],
            ["x", "--" + "a-" * 50_000 + "pass"],
            ["x", "//" + "_auth" * 20_000],
            ["x", "-pass", "pass:" * 20_000],
            ["x", "a" * 100_000 + "@"],
            ["x", "a:" * 50_000 + "b@"],
        ):
            with self.subTest(word=words[-1][:12]):
                start = time.process_time()
                redaction_words.mask_words(words)
                self.assertLess(time.process_time() - start, 1.0)


class AReaderSharingFlags(unittest.TestCase):
    def check_flag(self, raw: str) -> None:
        for shown in (
            rows.redact_secrets(raw),
            rows.safe_text(raw, 400),
            redaction_prose.mask_prose(raw),
        ):
            with self.subTest(raw=raw, shown=shown):
                self.assertNotIn("Synthetic", shown)
                self.assertIn(redaction_patterns.SECRET_MARKER, shown)
                self.assertIn("Next", shown)

    def test_a_reader_keeps_the_whole_direction_after_a_line_end_comma(self) -> None:
        sentence = "Never deploy to production."
        for sep in (" ", "="):
            for gap, row_gap in (("\n", " "), ("\r\n  ", "   ")):
                with self.subTest(sep=sep, gap=gap):
                    prefix = "Remove --password" + sep
                    raw = prefix + "," + gap + sentence
                    expected = prefix + "…REDACTED " + sentence
                    self.assertEqual(raw, rows.redact_secrets(raw))
                    self.assertEqual(prefix + "," + row_gap + sentence, rows.safe_text(raw, 400))
                    self.assertEqual(expected, redaction_prose.mask_prose(raw))
                    self.assertEqual((expected, False, True), direction_review(raw, 400))

    def test_a_reader_keeps_code_after_a_comma_only_in_prose_and_page_text(self) -> None:
        for ref in ("$SYNTHETIC", 'os.getenv("NAME")'):
            with self.subTest(ref=ref):
                raw = "Remove --password , " + ref
                expected = "Remove --password …REDACTED " + ref
                self.assertEqual(raw, rows.redact_secrets(raw))
                self.assertEqual(raw, rows.safe_text(raw, 400))
                self.assertEqual(expected, redaction_prose.mask_prose(raw))
                self.assertEqual((expected, False, True), direction_review(raw, 400))
                self.assertEqual(
                    ["Remove", "--password", "…REDACTED", "…REDACTED"],
                    redaction_words.mask_words(raw.split()),
                )

    def test_a_reader_keeps_the_next_line_after_an_unfinished_quote(self) -> None:
        instruction = "Never deploy build " + str(7) + " to production."
        value = "Orchid" + str(29671)
        for gap in ("\n", "\r\n", "\v", "\f", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"):
            for flag in ("--auth", "--client-secret"):
                for body in ("'", "'" + value, '"', '"' + value):
                    raw = "Remove " + flag + " " + body + gap + instruction
                    for surface, shown in render_text(raw, 4096).items():
                        with self.subTest(gap=gap, flag=flag, size=len(body), surface=surface):
                            self.assertTrue(instruction in shown and value not in shown)

        for gap in "\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029":
            with self.subTest(gap=gap):
                raw = "--password 'SyntheticFirst" + gap + "Next"
                self.assertEqual("--password '…REDACTED" + gap + "Next", rows.redact_secrets(raw))
                self.assertEqual("--password '…REDACTED Next", rows.safe_text(raw, 400))
                self.assertEqual("--password …REDACTED Next", redaction_prose.mask_prose(raw))

    def test_a_reader_can_share_an_echo_after_a_comma_and_an_unfinished_quote(self) -> None:
        words = ["cmd", "--password", ",", "'SyntheticWord"]
        values = redaction_words.masked_values(words)
        self.assertEqual([",", "'SyntheticWord", "SyntheticWord"], values)
        self.assertEqual(
            "echoed …REDACTED done", value_scrub.scrub_values("echoed SyntheticWord done", values)
        )

    def test_a_reader_can_end_a_command_at_the_flag_or_comma(self) -> None:
        for raw in ("Use --password ", "Use --password ,", "Use --password=,", "Use --password , "):
            self.assertEqual(raw, rows.redact_secrets(raw))
        self.assertEqual(["Use", "--password"], redaction_words.mask_words(["Use", "--password"]))
        self.assertEqual(
            ["Use", "--password", "…REDACTED"],
            redaction_words.mask_words(["Use", "--password", ","]),
        )

    def test_a_reader_gets_no_extra_mask_for_empty_or_closed_quotes(self) -> None:
        for raw in (
            "Use --password '\nNext",
            "Use --password , ''",
            """Use --password '  os.getenv("X") \nNext""",
        ):
            self.assertEqual(raw, rows.redact_secrets(raw))
        self.assertEqual(
            [("--password '", "SyntheticWord", True)],
            recognition.secret_values("--password 'SyntheticWord'"),
        )
        # masked_values filters empty strings, so check the aliases before that filter.
        self.assertEqual(
            (["--password", "…REDACTED"], []), redaction_words._mask_words(["--password", "'"])
        )

    def test_a_reader_keeps_words_outside_a_flag_and_its_value(self) -> None:
        raw = "Ops--password , Monday"
        self.assertEqual(raw, rows.redact_secrets(raw))
        self.assertEqual(
            "Use --password , …REDACTED,Next",
            rows.redact_secrets("Use --password , SyntheticWord,Next"),
        )

    def test_a_reader_gets_the_full_512_character_mask_after_a_comma(self) -> None:
        value = "Synthetic".ljust(511, "x") + "Z"
        self.assertEqual(
            "Use --password , …REDACTED!", rows.redact_secrets("Use --password , " + value + "!")
        )

    def test_a_reader_can_leave_a_flag_quote_unfinished_without_sharing_its_contents(self) -> None:
        for sep in (" ", "="):
            for quote in ("'", '"'):
                self.check_flag(f"--password{sep}{quote}SyntheticFirst SyntheticLast\nNext")

    def test_a_reader_can_put_a_comma_before_a_private_flag_value(self) -> None:
        for sep in (" ,", " , ", "=,", "=, "):
            self.check_flag(f"--password{sep}SyntheticWord Next")

    def test_a_reader_can_share_a_split_flag_and_its_echo(self) -> None:
        for sep in (" ,", " , ", "=,", "=, ", " '", "='"):
            words = ("--password" + sep + "SyntheticWord").split()
            with self.subTest(sep=sep):
                self.assertNotIn("SyntheticWord", " ".join(redaction_words.mask_words(words)))
                self.assertNotIn(
                    "SyntheticWord",
                    value_scrub.scrub_values("SyntheticWord", redaction_words.masked_values(words)),
                )

    def test_a_reader_keeps_code_references_and_sentence_delimiters_on_the_page(self) -> None:
        for raw in ("--password , $SYNTHETIC", "--password 'os.getenv('"):
            self.assertEqual(raw, rows.redact_secrets(raw))
        self.assertEqual(
            "--password , …REDACTED; Next",
            rows.redact_secrets("--password , SyntheticWord; Next"),
        )

    def test_a_reader_keeps_the_argument_after_a_closed_flag_quote(self) -> None:
        self.check_flag("--password 'SyntheticWord' --Next")
        self.check_flag("--password , 'SyntheticFirst SyntheticLast' --Next")


class LinkHostCredentialTest(unittest.TestCase):
    """A link's host that holds something Compass masks is never shown, even unmasked."""

    def test_a_reader_is_shown_no_host_that_holds_a_credential(self) -> None:
        # Made up, and built at runtime so no credential-shaped literal sits in the file.
        # The second is recognised only in capitals, which a lowercased host has lost.
        for name, fake in (("token", "ghp_" + "a1B2c3D4e5" * 4), ("key id", "AKIA" + "B7" * 8)):
            for start in ("https://", "www."):
                with self.subTest(credential=name, start=start):
                    self.assertIsNone(link_hosts._validated_link_host(f"{start}{fake}.example.com"))

    def test_a_reader_is_shown_an_ordinary_host(self) -> None:
        self.assertEqual(
            "docs.example.com", link_hosts._validated_link_host("https://docs.example.com/a")
        )


if __name__ == "__main__":
    unittest.main()
