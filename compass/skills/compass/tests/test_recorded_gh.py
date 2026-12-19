"""Recorded polls seen through both harnesses, without running gh."""

import unittest
from unittest import mock

from .test_claude_checks import ClaudeChecksTestCase
from .test_codex_checks import CodexChecksTestCase


class RecordedPolls(unittest.TestCase):
    def check_poll(self, command: str, expected: str, code: int, output: str) -> None:
        for adapter in (ClaudeChecksTestCase, CodexChecksTestCase):
            for suffix in ("", " &"):
                with self.subTest(adapter=adapter.__name__, command=command + suffix):
                    case = adapter()
                    try:
                        case.setUp()
                        if isinstance(case, ClaudeChecksTestCase):
                            text = f"Exit code {code}\n{output}" if code else output
                            case.session.bash(command + suffix, text, is_error=bool(code))
                        else:
                            case.rollout.command(command + suffix, output, exit_code=code)
                        # These recorded gh calls need no project script discovery.
                        with mock.patch("compass_runtime.project_scripts.load", return_value=None):
                            rows, scan = case.read()
                    finally:
                        case.doCleanups()
                    polls = [r for r in rows if r["subject"] in ("command", "ci_command")]
                    local = expected not in ("", "foreign")
                    self.assertEqual(int(bool(suffix and local)), scan["background_checks"])
                    self.assertEqual(int(not suffix and expected == "failed"), scan["ci_failed"])
                    self.assertEqual(0, scan["command_failed"])
                    if suffix or not expected:
                        self.assertEqual([], polls)
                    elif local:
                        self.assertEqual(
                            [("ci_command", expected)], [(r["subject"], r["result"]) for r in polls]
                        )
                    else:
                        (row,) = polls
                        self.assertEqual("command", row["subject"])
                        self.assertEqual("ci_poll_unbound", row["result_reason"])
                        self.assertTrue(row["cannot_fail"])

    def test_the_reader_counts_neither_help_nor_browser_launches(self) -> None:
        for command in (
            "gh pr checks -hh",
            "gh pr checks --web",
            "gh run view --web",
            "gh run view 42 --exit-status -vh",
            "gh run view 42 --exit-status -vw",
            "gh run view 42 --exit-status --web",
            "gh run view 42 --exit-status --help",
            "gh run view 42 --exit-status --exit-status=false",
            "gh run view 42 -- --exit-status",
        ):
            self.check_poll(command, "", 0, "Usage")

    def test_the_reader_sees_only_failures_from_the_session_repository(self) -> None:
        for switch in ("-R", "-R ", "-vR", "-vR ", "-vR=", "--repo="):
            for repo, result in (("acme/elsewhere", "foreign"), ("acme/widgets", "failed")):
                self.check_poll(f"gh run view 42 --exit-status {switch}{repo}", result, 1, "failed")

    def test_the_reader_sees_no_failed_test_for_a_flag_error(self) -> None:
        for command in (
            "gh pr checks 7 --dry-run",
            "gh pr checks 7 -x",
            "gh pr checks 7 --interval",
            "gh pr checks 7 --watch=maybe",
            "gh pr checks 7 --watch -iwrong",
            "gh pr checks 7 -v",
            "gh pr checks 7 -",
            "gh pr checks 7 --watch -i09",
            "gh pr checks 7 --watch -i9223372036854775808",
            "gh pr checks 7 --watch -i\u0661",
            'gh pr checks 7 --watch -i " 5"',
            "gh run view 42 --exit-status -a+1",
            "gh run view 42 --exit-status -a18446744073709551616",
            "gh run view 42 --exit-status -a09",
            "gh run view 42 --exit-status -vR",
            "gh run view 42 --exit-status --watch",
            "gh run view 42 --exit-status -a=-1",
            "gh pr checks 7 --json=",
        ):
            self.check_poll(command, "", 1, "unknown flag: --dry-run")

    def test_the_reader_keeps_results_when_values_look_like_switches(self) -> None:
        self.check_poll("gh pr checks --web -w=false -- 7", "passed", 0, "build\tpass")
        self.check_poll("gh pr checks --json name -thwR -- 7", "failed", 1, "build\tfail")
        self.check_poll("gh pr checks 7", "not-recorded", 8, "pending")
        self.check_poll("gh run view 42 --exit-status=true -vj123", "failed", 1, "failed")
        self.check_poll("gh pr checks 7 --json name -t --help", "passed", 0, "build")

    def test_the_reader_does_not_mistake_gh_usage_text_for_a_failure(self) -> None:
        for command in ("gh pr checks 7 --json bad", "gh run view 42 --exit-status --json bad"):
            self.check_poll(
                command,
                "not-recorded",
                1,
                'Unknown JSON field: "bad"\nAvailable fields:\n  name\n  status\n  url',
            )
        self.check_poll(
            "gh pr checks 7 --required",
            "not-recorded",
            1,
            "unknown flag: --required\n\nUsage: gh pr checks",
        )
        self.check_poll("gh pr checks 7", "failed", 1, "unknown flag: --dry-run\tfail\t1m")
        for error in (
            "unknown shorthand flag: 'x' in -x",
            "flag needs an argument: --required",
            'invalid argument "oops" for "--required" flag: must be true or false',
            "gh: unknown flag: --required",
            "cannot use `--jq` without specifying `--json`",
            "specify only one of --log or --log-failed",
        ):
            self.check_poll("gh pr checks 7 --required", "not-recorded", 1, error)

    def test_the_reader_skips_polls_that_only_print_usage(self) -> None:
        for command, error in (
            (
                "gh run view 42 --exit-status=true --log --log-failed",
                "specify only one of --log or --log-failed",
            ),
            (
                "gh run view 42 --exit-status --log --log-failed",
                "specify only one of --log or --log-failed",
            ),
            (
                "gh run view 42 --exit-status=true --jq .",
                "cannot use `--jq` without specifying `--json`",
            ),
            (
                "gh pr checks --web -w=false -i5 -- 7",
                "cannot use `--interval` flag without `--watch` flag",
            ),
            ("gh pr checks --interval=5 7", "cannot use `--interval` flag without `--watch` flag"),
            (
                "gh pr checks 7 --watch=false -i5",
                "cannot use `--interval` flag without `--watch` flag",
            ),
            (
                "gh run view 42 --exit-status=false --log --log-failed",
                "specify only one of --log or --log-failed",
            ),
            ("gh pr checks 7 --web=true --json name", "cannot use `--web` with `--json`"),
            ("gh pr checks 7 --web --json name", "cannot use `--web` with `--json`"),
            ("gh pr checks 7 --web=false --json name", "cannot use `--web` with `--json`"),
            ("gh pr checks 7 --fail-fast", "cannot use `--fail-fast` flag without `--watch` flag"),
            ("gh pr checks 7 --watch --json name", "cannot use `--watch` with `--json` flag"),
            ("gh pr checks 7 --jq .", "cannot use `--jq` without specifying `--json`"),
            ("gh pr checks 7 --template x", "cannot use `--template` without specifying `--json`"),
        ):
            self.check_poll(command, "", 1, error)

    def test_the_reader_sees_no_run_failure_for_login_or_cancellation(self) -> None:
        for command in ("gh run view 42 --exit-status", "gh run view 42 --exit-status=true"):
            for code, output in (
                (4, "login required"),
                (2, "cancelled"),
                (1, "To get started with GitHub CLI, please run:  gh auth login"),
            ):
                self.check_poll(command, "not-recorded", code, output)
            self.check_poll(command, "failed", 1, "build\tfail\t1m")

    def test_the_reader_keeps_failures_with_valid_integer_and_boolean_spellings(self) -> None:
        for command in (
            "gh run view 42 --exit-status -a01",
            "gh pr checks 7 --watch -i05",
            "gh pr checks 7 --watch --fail-fast --interval=5",
            "gh run view 42 --exit-status=T --attempt=1 --log",
            "gh run view 42 --exit-status --log-failed",
            "gh pr checks 7 --web=F --required",
            "gh pr checks 7 --json name --jq .",
        ):
            self.check_poll(command, "failed", 1, "build\tfail")
