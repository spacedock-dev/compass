"""What a check's output says: passed, failed or not recorded, and the scrubbed tail."""

from __future__ import annotations

import functools
import hashlib
import os
import re
import threading
from collections import OrderedDict
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from . import record_text, records, shell_checks, value_scrub
from .redaction import output as redaction_output
from .redaction import rows as redaction_rows
from .redaction import words as redaction_words
from .redaction.patterns import _SECRET_MARKER
from .shell_lexer import _PYTHON_RE, _REDIRECT_RE

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator


# The existing ledger cap (`reading_records.LEDGER_SUMMARY_CAP_CHARS`), which item 5 names.
TOOL_REPORT_TAIL_CHARS = 180
# What a per-call output tail becomes in the prompt when its masked values could not be searched
# (`value_scrub.scrub`): a sentence saying so, never the output with a value in it.
TAIL_WITHHELD = "[output withheld: its masked values could not all be searched]"
_INFO = "\u2139"  # node's summary glyph, written as an escape so review can read it
# Item 2, source (ii): summary lines. A failure anywhere in the tail wins over a
# pass, because a run that printed both failed. Matched per line: node prints
# its pass and fail counts on lines of their own.
_SUMMARY_FAILED = re.compile(
    rf"\b[1-9]\d* failed\b|^FAILED \(|^\s*Tests:.*\b[1-9]\d* failed|^{_INFO} fail [1-9]\d*\s*$"
    r"|^FAIL\b|test result: FAILED|\b[1-9]\d* errors?\b(?! \(\d+ fixed, 0 remaining\))",
    re.MULTILINE,
)
# A pass counts only when nothing else in the tail records a failure (owner,
# 2026-09-24). Node's pass count alone is not a pass: node prints the fail count
# on the line after it, so a tail that kept one and lost the other says nothing
# about failures. Go's `ok  <pkg>` is not a pass either: go passes come from the
# error flag alone. unittest's `OK` must be the whole line, with the counts it prints
# beside it: `OK (skipped=4)`, `OK (expected failures=1)` and both together.
_UNITTEST_OK = r"^OK(?: \((?:[a-z ]+=\d+(?:, )?)+\))?\s*$"
_SUMMARY_PASSED = re.compile(
    rf"\b\d+ passed\b|{_UNITTEST_OK}|^\s*Tests:\s.*\b\d+ passed|^{_INFO} fail 0\s*$"
    r"|test result: ok|^Success: no issues found|^All checks passed!",
    re.MULTILINE,
)
# Source (iii): may record a failure, never a pass. Node's cancelled count is
# one: a timed-out test prints `fail 0` beside it and exits 1 (measured on node
# 26, review 2026-09-24).
_FAILURE_MARKER = re.compile(
    r"\u2716|failing tests:|AssertionError|ERR_ASSERTION|^FAILED |^ERROR |--- FAIL:|panicked at"
    rf"|error TS\d*|^{_INFO} cancelled [1-9]\d*\s*$",
    re.MULTILINE,
)
# A pass that ran nothing is not a pass, from the flag or from a summary: it
# reads "ran, result not recorded". go's `[no test files]` counts only when no
# package printed `ok`.
_RAN_NOTHING = re.compile(
    rf"^{_INFO} pass 0\s*$|(?<![\d.])0 passed\b|^Ran 0 tests\b|\[no tests to run\]",
    re.MULTILINE,
)
# jest and vitest under `--passWithNoTests` exit zero for an empty selection, and a monorepo run can
# print that beside a package that ran tests. It speaks for the run only where no `Tests` line
# holds a passed count (jest `Tests:  5 passed, 5 total`, vitest ` Tests  5 passed (5)`). Only that
# line counts: `Test Suites: 1 passed` can sit beside `Tests: 0 total`. `(?<![\d.])` keeps
# `0 passed` and `10 passed` apart, as `_RAN_NOTHING` does.
_JS_NO_TESTS = re.compile(r"^No tests? (?:files? )?found, exiting with code 0", re.MULTILINE)
_JS_RAN_TESTS = re.compile(r"^\s*Tests:?\s.*(?<![\d.])[1-9]\d* passed\b", re.MULTILINE)
# Maven prints this for each module with no tests, so it speaks for the run only where no module
# ran one (`Tests run: 5`), as go's `[no test files]` does.
_MAVEN_NO_TESTS = re.compile(r"^\[INFO\] No tests to run\.", re.MULTILINE)
_MAVEN_RAN_TESTS = re.compile(r"Tests run: [1-9]")
_NO_TEST_FILES = re.compile(r"\[no test files\]")
_GO_OK = re.compile(r"^ok\s", re.MULTILINE)
# A true error flag is a run that exited nonzero only when Claude Code says so;
# any other flagged result is a call that never ran: a rejection, a cancelled
# parallel call, a sibling error, a hook block or an input error (measured:
# 89% of flagged Bash results open this way; verifier, 2026-09-24).
_EXITED_RE = re.compile(r"\AExit code [1-9]\d*\b")


def _evidence_at(run: dict[str, Any]) -> float:
    """A run's result time, or its call time where no result arrived."""
    result_at = run.get("result_at")
    return float(result_at if result_at is not None else run["at"])


def _check_identity(directory: str, words: list[str], *, unplaced: str = "") -> str:
    """Item 4's "same check": the directory it ran in and its stripped segment,
    without redirects (review, 2026-09-24: the directory is part of it)."""
    identity = directory + "\0" + " ".join(word for word in words if not _REDIRECT_RE.match(word))
    # Unknown placement must not erase a failure at a known path, or claim
    # a later unknown run was the same check (DRC-4727/4728).
    return identity + "\0unplaced\0" + unplaced if unplaced else identity


def _check_coverage(
    directory: str, words: list[str], worker: str, raw: tuple[str, ...]
) -> dict[str, Any] | None:
    """Closed explicit Python selectors, hashed before any replay checkpoint.

    Only a matching interpreter, runner, directory and worker may cover a
    narrower selector. Filtering options and implicit discovery prove nothing.
    """
    if not directory or len(words) < 4 or words[1] != "-m":
        return None
    runner = words[2]
    original = next((i for i in range(len(raw) - 1) if raw[i : i + 2] == ("-m", runner)), None)
    if original is None:
        return None
    execution = "\0".join(raw[: original + 2])
    if not _PYTHON_RE.fullmatch(words[0]) or runner not in {"unittest", "pytest"}:
        return None
    selectors = [word for word in words[3:] if word not in {"-v", "-q", "--verbose", "--quiet"}]
    if not selectors or any(word.startswith("-") for word in selectors):
        return None
    pattern = (
        r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*"
        if runner == "unittest"
        else (r"(?:[\w.-]+/)*[\w.-]+\.py(?:::[A-Za-z_]\w*)*")
    )
    if any(re.fullmatch(pattern, word) is None for word in selectors):
        return None

    def digest(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()

    ancestors = []
    for word in selectors:
        segments = word.split("." if runner == "unittest" else "::")
        joiner = "." if runner == "unittest" else "::"
        ancestors.append(
            tuple(digest(joiner.join(segments[:k])) for k in range(1, len(segments) + 1))
        )
    return {
        "scope": digest(f"{directory}\0{execution}\0{worker}"),
        "selectors": tuple(digest(word) for word in selectors),
        "ancestors": tuple(ancestors),
    }


def _covers_check(passed: dict[str, Any], failed: dict[str, Any]) -> bool:
    cover, old = passed.get("coverage"), failed.get("coverage")
    return bool(
        isinstance(cover, dict)
        and isinstance(old, dict)
        and cover["scope"] == old["scope"]
        and _evidence_at(passed) > _evidence_at(failed)
        and all(set(cover["selectors"]) & set(ancestors) for ancestors in old["ancestors"])
    )


class _Result(NamedTuple):
    """A call's `tool_result` block, and the time of the record that holds it."""

    block: dict[str, Any]
    at: float | None
    # The record's own `toolUseResult`, read for `gitOperation.pr` and nothing else.
    meta: dict[str, Any] | None = None
    # The harness's own structured exit code, where it records one (Codex's `CommandExecution`).
    # Claude Code records none: its exit code is only ever the `Exit code N` line of the text.
    exit_code: int | None = None
    # True where the harness records a status that is not known (a Codex exit code that is
    # negative, missing or not an integer): no line of the output is read as the result.
    status_unknown: bool = False


class _CheckResults(dict[str, _Result]):
    """Call and result positions within each Claude transcript, before calls are merged."""

    def __init__(self) -> None:
        super().__init__()
        self.order: dict[tuple[str, str, str], int] = {}

    def index_stream(self, records_: list[dict[str, Any]], stream: str) -> None:
        position = 0
        for record in records_:
            if (record.get("isSidechain") is True) != bool(stream):
                continue
            content = records.message_dict(record).get("content")
            for block in content if isinstance(content, list) else ():
                if not isinstance(block, dict):
                    continue
                kind = block.get("type")
                if kind not in ("tool_use", "tool_result"):
                    continue
                call_id = block.get("id" if kind == "tool_use" else "tool_use_id")
                if isinstance(call_id, str):
                    self.order.setdefault((stream, call_id, kind), position)
                    position += 1


def _tool_result_blocks(
    transcript: list[dict[str, Any]], *, sidechain: bool = False
) -> dict[str, _Result]:
    """Each call's result, by call id. `sidechain` reads a subagent's own
    transcript, where every record is one; a parent's reads none of them."""
    results: dict[str, _Result] = {}
    for record in transcript:
        if record.get("type") != "user" or (record.get("isSidechain") is True) is not sidechain:
            continue
        content = records.message_dict(record).get("content")
        at = record_text._record_timestamp(record)  # noqa: SLF001
        for block in content if isinstance(content, list) else ():
            if isinstance(block, dict) and block.get("type") == "tool_result":
                call_id = block.get("tool_use_id")
                if isinstance(call_id, str) and call_id:
                    meta = record.get("toolUseResult")
                    results[call_id] = _Result(block, at, meta if isinstance(meta, dict) else None)
    return results


# Past this a hook's stdout is not read: a rewritten command is a line, and an output that size
# is something else wearing the attachment's name.
_HOOK_STDOUT_MAX_CHARS = 64 * 1024


def _hook_rewritten_commands(transcript: list[dict[str, Any]]) -> dict[str, str]:
    """The command each PreToolUse hook substituted for a Bash call, by call id.

    Claude Code keeps the command the agent typed in the `tool_use` block and records the hook's
    rewrite beside it, as an attachment whose `stdout` carries `updatedInput.command`. The output
    the call returned is the rewritten command's, so a check is the command that ran
    (`docs/design-reading-a-session.md#amended-2026-10-27-the-command-a-hook-rewrote-is-the-command-that-ran`).
    A stdout that is not a JSON object, or carries no non-empty string command, is no rewrite.
    """
    found: dict[str, str] = {}
    for record in transcript:
        attachment = record.get("attachment")
        if (
            record.get("type") != "attachment"
            or not isinstance(attachment, dict)
            or attachment.get("hookName") != "PreToolUse:Bash"
        ):
            continue
        call_id, stdout = attachment.get("toolUseID"), attachment.get("stdout")
        if not isinstance(call_id, str) or not isinstance(stdout, str):
            continue
        if not stdout or len(stdout) > _HOOK_STDOUT_MAX_CHARS:
            continue
        output = record_text._json_dict(stdout.encode("utf-8", "replace"))  # noqa: SLF001
        specific = output.get("hookSpecificOutput") if output else None
        updated = specific.get("updatedInput") if isinstance(specific, dict) else None
        command = updated.get("command") if isinstance(updated, dict) else None
        if isinstance(command, str) and command.strip():
            found[call_id] = command
    return found


def _claude_tool_uses(
    transcript: list[dict[str, Any]], *, sidechain: bool = False
) -> Iterator[tuple[float, str, str, str, dict[str, Any], str]]:
    """`(at, cwd, call id, tool name, input, worker)` for one transcript's own
    calls: the root session's, or with `sidechain` a subagent's, whose worker
    is `SUBAGENT_WORKER`. A sidechain record inside a parent's own file is
    read by neither (none in 300 parent transcripts measured, 2026-09-28)."""
    worker = SUBAGENT_WORKER if sidechain else ""
    rewritten = _hook_rewritten_commands(transcript)
    for record in transcript:
        if (
            record.get("type") != "assistant"
            or (record.get("isSidechain") is True) is not sidechain
        ):
            continue
        content = records.message_dict(record).get("content")
        at = record_text._record_timestamp(record)  # noqa: SLF001
        if not isinstance(content, list) or at is None:
            continue
        cwd = record.get("cwd")
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            call_id, name, tool_input = block.get("id"), block.get("name"), block.get("input")
            if isinstance(call_id, str) and isinstance(name, str) and isinstance(tool_input, dict):
                if name == "Bash" and call_id in rewritten:
                    tool_input = {**tool_input, "command": rewritten[call_id]}
                yield at, cwd if isinstance(cwd, str) else "", call_id, name, tool_input, worker


def _tool_result_text(block: dict[str, Any]) -> str:
    content = block.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(part.get("text"))
            for part in content
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
    return ""


# Lines Claude Code appends to a Bash result, none of them the command's output. A closed list of
# exact shapes, read only at the end of the output: the same words in the middle are the command's.
_CLAUDE_CODE_TRAILERS = (
    re.compile(r"Shell cwd was reset to .+"),
    re.compile(
        r"\[This command modified \d+ files? you've previously read: .*"
        r" Call Read before editing\.\]"
    ),
    re.compile(r"\(Bash completed with no output\)"),
)


def _without_trailer(text: str) -> str:
    """The output without Claude Code's own trailer lines at its end.

    They end most results that print nothing else, and pushed the summary out of the
    window in about a tenth of the no-pattern tails of a 925-tail measurement.
    """
    lines = text.rstrip().split("\n")
    while lines and (
        not lines[-1].strip() or any(shape.fullmatch(lines[-1]) for shape in _CLAUDE_CODE_TRAILERS)
    ):
        lines.pop()
    return "\n".join(lines)


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_PYTEST_COUNT = r"\d+ (?:passed|failed|skipped|deselected|xfailed|xpassed|warnings?|errors?|rerun)"
_PYTEST_TIMING = r" in [\d.]+s(?: \(\d+:\d{2}:\d{2}\))?(?: =+)?"


def _pytest_line(verdict: str) -> re.Pattern[str]:
    """A pytest summary line holding at least one `verdict` count, with its timing."""
    return re.compile(
        rf"(?:=+ )?(?:{_PYTEST_COUNT}, )*[1-9]\d* {verdict}(?:, {_PYTEST_COUNT})*{_PYTEST_TIMING}"
    )


# Each runner's own last-line summaries, whole line and keyed by runner: (pass, fail). A runner
# that prints nothing (`tsc`, `eslint`) has no row, so it never takes another command's
# line. The rule:
# [DEC-29](docs/design-reading-a-session.md#amended-2026-10-27-owner-a-checks-own-summary-on-the-last-line-records-its-result)  # noqa: E501
_LAST_LINE_SUMMARIES: dict[str, tuple[re.Pattern[str], re.Pattern[str]]] = {
    "unittest": (re.compile(_UNITTEST_OK), re.compile(r"FAILED \(.+\)")),
    "pytest": (_pytest_line("passed"), _pytest_line("(?:failed|errors?)")),
    "mypy": (
        re.compile(r"Success: no issues found in \d+ source files?"),
        re.compile(r"Found [1-9]\d* errors? in \d+ files?(?: \(checked \d+ source files?\))?"),
    ),
    "ruff": (
        re.compile(r"All checks passed!"),
        re.compile(r"Found [1-9]\d* errors?\.|\[\*\] \d+ fixable with the .+|No fixes available.*"),
    ),
    "vitest": (
        re.compile(r"\s*Tests\s+(?:\d+ \w+ \| )*[1-9]\d* passed(?: \| \d+ \w+)*(?: \(\d+\))?\s*"),
        re.compile(r"\s*Tests\s+(?:\d+ \w+ \| )*[1-9]\d* failed(?: \| \d+ \w+)*(?: \(\d+\))?\s*"),
    ),
    "node": (re.compile(rf"{_INFO} fail 0"), re.compile(rf"{_INFO} fail [1-9]\d*")),
    # Biome's last line, measured on 2.5 with and without colour: `Checked N files in Xms. No
    # fixes applied.` for a run that found nothing to report, and either `Found N errors.` or the
    # closing `Some errors were emitted while running checks.` (led by U+00D7 or U+2716, never an
    # ASCII `x`) for one that did. Which of the two ends a failing run depends on how the streams
    # interleave.
    "biome": (
        re.compile(r"Checked [1-9]\d* files? in \S+\. No fixes (?:applied|needed)\."),
        re.compile(
            r"Found [1-9]\d* errors?\.|\s*[\u00d7\u2716] Some errors were emitted while running"
            r" checks\."
        ),
    ),
    # Gradle's own build verdict, which `gradle check` and `gradle test` share. Its `N actionable
    # tasks` line comes after it, so `_TRAILING_LINES` skips that.
    "gradle": (
        re.compile(r"BUILD SUCCESSFUL in (?:\d+(?:ms|[hms]) ?)+"),
        re.compile(r"BUILD FAILED in (?:\d+(?:ms|[hms]) ?)+"),
    ),
}


# Lines a runner prints after its summary line, skipped only from the end of the output.
_TRAILING_LINES: dict[str, re.Pattern[str]] = {
    "vitest": re.compile(r"\s*(?:Start at|Duration)\s"),
    "node": re.compile(rf"{_INFO} (?:cancelled|skipped|todo|duration_ms)\b"),
    "gradle": re.compile(
        r"\d+ actionable tasks?:.*|Configuration cache entry (?:stored|reused)\.?|"
        r"Consider enabling configuration cache.*"
    ),
}
# A pass line is refused when an earlier line of the window already records a failure, because a
# runner whose two streams interleave can print its pass line last.
_FAILS_ANYWHERE: dict[str, re.Pattern[str]] = {
    "biome": re.compile(r"Found [1-9]\d* errors?\.|[\u00d7\u2716] Some errors were emitted"),
}
_NODE_CANCELLED = re.compile(rf"{_INFO} cancelled [1-9]\d*\s*")
_UNITTEST_RAN = re.compile(r"Ran ([1-9]\d*) tests? in \S+")
_LAST_LINE_MAX = 200


def _summary_runner(words: list[str]) -> str:
    """The key in `_LAST_LINE_SUMMARIES` for a stripped check segment, or ""."""
    words = shell_checks._runner_words(words)  # noqa: SLF001
    if _PYTHON_RE.match(words[0]) and words[1:3] == ["-m", "unittest"]:
        return "unittest"
    if _PYTHON_RE.match(words[0]) and _RUN_TESTS_SCRIPT.fullmatch(
        os.path.basename(words[1:2][0] if words[1:2] else "")
    ):
        # A project's own unittest wrapper (`scripts/run_tests.py` here, Django's `runtests.py`):
        # its summary is unittest's, and it is read under unittest's rules, `Ran N tests` and all.
        return "unittest"
    if os.path.basename(words[0]) in ("pytest", "py.test") or (
        _PYTHON_RE.match(words[0]) and words[1:3] == ["-m", "pytest"]
    ):
        return "pytest"
    if words[0] in ("mypy", "vitest"):
        return words[0]
    return _SUMMARY_PREFIXES.get(tuple(words[:2]), _node_or_gradle_runner(words))


_SUMMARY_PREFIXES: dict[tuple[str, ...], str] = {
    ("ruff", "check"): "ruff",
    ("biome", "check"): "biome",
    ("biome", "ci"): "biome",
}


def _node_or_gradle_runner(words: list[str]) -> str:
    if os.path.basename(words[0]) in ("gradle", "gradlew") and words[1:2] in (["check"], ["test"]):
        return "gradle"
    return "node" if words[0] == "node" and "--test" in words else ""


@functools.lru_cache(maxsize=8)
def _redacted(text: str) -> str:
    """`rows.redact_secrets`, which reads nothing but its argument, remembered for the call at
    hand: each check in a shell call redacted the call's whole output again, and on an 18-hour
    session with its subagents that was 22 of 34 seconds (measured 2026-10-28)."""
    return redaction_rows.redact_secrets(text)


def _last_line_summary(words: list[str], text: str, *, trailers: bool = True) -> str:
    """ "passed" or "failed" when the last non-empty line of the output is a summary the check's
    own runner prints, and "" otherwise. Only that line is read: an earlier line may belong to any
    command in the call (measured: reading the whole window flipped 12 of 139 runs to false
    failures). `trailers` strips Claude Code's own trailer lines first; on another harness's
    output those words are the program's."""
    runner = _summary_runner(words)
    lines = [
        line for line in (_without_trailer(text) if trailers else text).split("\n") if line.strip()
    ]
    if not runner or not lines:
        return ""
    lines = [_ANSI_RE.sub("", line).rstrip() for line in lines[-6:]]
    trailing = _TRAILING_LINES.get(runner)
    # A skipped trailer may still carry a verdict: node prints `fail 0` above a nonzero
    # `cancelled` count when a test timed out, and that run exits 1 (review, 2026-10-27).
    cancelled = False
    while trailing is not None and len(lines) > 1 and trailing.match(lines[-1]):
        cancelled = cancelled or bool(_NODE_CANCELLED.fullmatch(lines.pop()))
    last = lines[-1]
    if len(last) > _LAST_LINE_MAX:
        return ""
    passed, failed = _LAST_LINE_SUMMARIES[runner]
    if failed.fullmatch(last):
        return "failed"
    if not passed.fullmatch(last) or cancelled:
        return ""
    return "" if _pass_is_refused(runner, lines, words) else "passed"


def _pass_is_refused(runner: str, lines: list[str], words: list[str] | None = None) -> bool:
    anywhere = _FAILS_ANYWHERE.get(runner)
    if anywhere is not None and any(anywhere.search(line) for line in lines[:-1]):
        return True
    # unittest prints `OK` after an empty discovery too, so a pass needs a real count before it,
    # unless the command names the tests it runs: a named module, class or method is never an
    # empty discovery (owner, 2026-10-28), and `| tail -1` keeps only the `OK`.
    return (
        runner == "unittest"
        and not (len(lines) > 1 and _UNITTEST_RAN.match(lines[-2]))
        and not _explicit_unittest(words or [])
    )


_UNITTEST_SELECTOR = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")
_UNITTEST_QUIET_FLAGS = frozenset({"-v", "-q", "--verbose", "--quiet", "-b", "--buffer"})
_RUN_TESTS_SCRIPT = re.compile(r"run_?tests?\.py")
# The last part of a name must read as a test module, class or method. A package (`tests`) names
# no test: on Python 3.11 `python -m unittest tests` printed `Ran 0 tests` and `OK` (review,
# 2026-10-28), the empty discovery the rule refuses.
_UNITTEST_NAMED = re.compile(r"(?!tests?$)(?:test\w*|\w*Tests?\w*|\w*_test)")


def _explicit_unittest(words: list[str]) -> bool:
    """`python -m unittest` naming at least one dotted test name and no discovery or pattern."""
    words = shell_checks._runner_words(words) if words else []  # noqa: SLF001
    if len(words) < 4 or not _PYTHON_RE.match(words[0]) or words[1:3] != ["-m", "unittest"]:
        return False
    named = [word for word in words[3:] if word not in _UNITTEST_QUIET_FLAGS]
    return bool(named) and all(
        _UNITTEST_SELECTOR.fullmatch(word) and _UNITTEST_NAMED.fullmatch(word.rsplit(".", 1)[-1])
        for word in named
    )


def _ran_nothing(tail: str) -> bool:
    return (
        bool(_RAN_NOTHING.search(tail))
        or (bool(_NO_TEST_FILES.search(tail)) and not _GO_OK.search(tail))
        or (bool(_MAVEN_NO_TESTS.search(tail)) and not _MAVEN_RAN_TESTS.search(tail))
        or (bool(_JS_NO_TESTS.search(tail)) and not _JS_RAN_TESTS.search(tail))
    )


def _rtk_outcome(tail: str, flag_result: str) -> tuple[str, str]:
    """rtk may rewrite output, so its runs read the flag alone (owner), and failure text beside
    a passing flag withholds it (V5)."""
    if flag_result == "passed" and (_SUMMARY_FAILED.search(tail) or _FAILURE_MARKER.search(tail)):
        return "not-recorded", ""
    return (flag_result, "flag") if flag_result else ("not-recorded", "")


def _summary_outcome(
    summary: str, flag_result: str, *, flag_failed: bool = False
) -> tuple[str, str]:
    """A last-line result beside the flag: a failing summary overrides a passing flag, and any
    other flag reading stands. A failing flag that speaks for no one check (`flag_result` is
    empty) cannot be outvoted by a passing summary: the failure may be a command whose output
    the last line is not, so the check is withheld."""
    if flag_failed:
        if flag_result == "failed":
            return "failed", "flag"
        return ("failed", "summary") if summary == "failed" else ("not-recorded", "")
    if flag_result == "passed" and summary == "failed":
        return "failed", "summary"
    return (flag_result, "flag") if flag_result else (summary, "summary")


def _tail_result(tail: str) -> tuple[str, str] | None:
    """Sources (ii) and (iii), failure first; a pass needs no failure beside it."""
    if _SUMMARY_FAILED.search(tail):
        return "failed", "summary"
    if _FAILURE_MARKER.search(tail):
        return "failed", "marker"
    if _SUMMARY_PASSED.search(tail) and not _ran_nothing(tail):
        return "passed", "summary"
    return None


# gh's own error shapes. gh prints an error and no check rows, and a check row is tab-separated
# (name, state, time, link), so output holding a tab is a run that reported checks, whatever a
# check name or a line among the rows looks like, and a failing run keeps its failure.
_NOT_A_CI_FAILURE = re.compile(
    r"^(?:\w+: )*(?:no checks reported|HTTP \d{3}\b|could not resolve|authentication\b"
    r"|.*\bgh auth login\b|.*\(HTTP \d{3}\)$)",
    re.IGNORECASE,
)
_GH_FLAG_ERROR = re.compile(
    r"^(?:gh: )?(?:unknown (?:shorthand )?flag:|unknown JSON field:|flag needs an argument:"
    r"|cannot use `--|specify only one of --|invalid argument .* for .* flag\b)",
    re.IGNORECASE,
)
# gh's longest error is the login prompt, three lines; more than this is not one message.
_GH_ERROR_MAX_LINES = 4
# The shapes above backtrack on a long first line (a hundred thousand `a: ` took 23 s), and a gh
# error line is a sentence, so a longer first line is not read as one.
_GH_ERROR_LINE_MAX = 300
_EXIT_CODE_RE = re.compile(r"\AExit code (\d+)\b")


def _gh_error_line(text: str) -> bool:
    """Whether the whole output is one gh error message: short, tab-free, opening on an error."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines and _EXIT_CODE_RE.match(lines[0]):
        lines = lines[1:]
    return (
        bool(lines)
        and len(lines) <= _GH_ERROR_MAX_LINES
        and "\t" not in text
        and len(lines[0]) <= _GH_ERROR_LINE_MAX
        and _NOT_A_CI_FAILURE.match(lines[0]) is not None
    )


def _ci_outcome(
    ci: str, outcome: str, source: str, text: str, exit_code: int | None = None
) -> tuple[str, str]:
    """What a CI read's flag result stands for once its exit code is read.

    `exit_code` is the harness's structured code where it records one (Codex). Without it the code
    is read from Claude Code's `Exit code N` line; Codex's output carries no such line, so reading
    only the text would leave every Codex CI read with no result.
    """
    if ci and outcome == "failed" and "\t" not in text:
        # Usage and field lists can follow a flag error for many lines.
        first = _EXIT_CODE_RE.sub("", text, count=1).lstrip()[:_GH_ERROR_LINE_MAX].splitlines()
        if first and _GH_FLAG_ERROR.match(first[0]):
            return "not-recorded", ""
    if ci in ("pr_checks", "run_view") and outcome == "failed":
        # Only exit 1 is a failing check. 8 is pending, 2 a cancelled run and 4 a missing login,
        # and exit 1 also reports a pull request with no CI or a request that failed.
        if exit_code is not None:
            failure = exit_code == 1
        else:
            exited = _EXIT_CODE_RE.match(text)
            # Claude can report a run failure with only the tool error flag.
            # Compare as text since an exit code may contain thousands of digits.
            failure = exited[1].lstrip("0") == "1" if exited else ci == "run_view"
        if not failure or _gh_error_line(text):
            return "not-recorded", ""
    elif ci == "run_view" and outcome == "passed":
        # Exit 0 also means a run still in progress, so only its failure counts.
        return "not-recorded", ""
    return outcome, source


def _flag_result(flag: object, *, last: bool, all_and: bool, alone: bool) -> str:
    """What the call's error flag says about one check in it (review and
    verifier, 2026-09-24).

    The flag is the whole call's status. A pass through `&&` alone passes every
    check, and a pass otherwise speaks for the last segment. A failure speaks
    only for a call of one segment, after `cd`, assignments and wrappers are
    stripped, since any other stage may be the one that failed.
    """
    if not isinstance(flag, bool):
        return ""
    if flag:
        return "failed" if alone else ""
    return "passed" if last or all_and else ""


# Scrubbed tails held across collections. A refresh re-reads every transcript and rebuilds its
# tally, so without this each call's tail compiled its value set again:
# `value_scrub._scrub_patterns` keeps 2 sets and Python's regex cache 512 patterns (six per set),
# and 95 distinct sets took 7.4 s per refresh. 4,096 tails of at most `TOOL_REPORT_TAIL_CHARS`
# characters is about 1 MB.
SCRUBBED_TAILS_MAX: Final = 4096


class _TailCache:
    """A bounded least-recently-used map from (output, masked values) to the scrubbed tail.

    Keyed by digests of both, so it holds no masked value: the key is a hash and the result is the
    text already published. The tail is a pure function of the two, so nothing can go stale.
    """

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._lock = threading.Lock()
        self._held: OrderedDict[tuple[bytes, bytes], str] = OrderedDict()

    def __len__(self) -> int:
        with self._lock:
            return len(self._held)

    def __iter__(self) -> Iterator[tuple[bytes, bytes]]:
        with self._lock:
            return iter(list(self._held))

    def clear(self) -> None:
        with self._lock:
            self._held.clear()

    def get(self, key: tuple[bytes, bytes]) -> str | None:
        with self._lock:
            found = self._held.get(key)
            if found is not None:
                self._held.move_to_end(key)
            return found

    def put(self, key: tuple[bytes, bytes], tail: str) -> None:
        with self._lock:
            self._held[key] = tail
            self._held.move_to_end(key)
            while len(self._held) > self._limit:
                self._held.popitem(last=False)


_scrubbed_tails: Final = _TailCache(SCRUBBED_TAILS_MAX)


class _CallValues(set[str]):
    def __init__(self) -> None:
        super().__init__()
        self.earlier: set[str] = set()
        self.added: set[str] = set()
        self.late: set[str] = set()
        self.nested: set[str] = set()


def _scrubbed_tail(text: str, values: Iterable[str]) -> str:
    """The output tail with every value the call masked removed first:
    an echoed command repeats it, and the tail reaches the prompt row
    (review, 2026-09-27). Redaction then runs over the whole window, and the
    cut comes last (item 5). A scrub that could not finish leaves `TAIL_WITHHELD`.

    Held across collections by digest of the output and of the value set, so a changed set is
    scrubbed again and an unchanged one costs a hash, not a compile (`_scrubbed_tails`)."""
    aliases = sorted(set(values))
    earlier = (
        sorted(set(values.earlier))
        if isinstance(values, (redaction_words.EchoValues, _CallValues))
        else aliases
    )
    added = sorted(getattr(values, "added", ()))
    late = sorted(getattr(values, "late", ()))
    nested = sorted(getattr(values, "nested", ()))
    key = (
        hashlib.sha256(text.encode("utf-8", "surrogatepass")).digest(),
        hashlib.sha256(
            repr((aliases, earlier, added, late, nested)).encode("utf-8", "surrogatepass")
        ).digest(),
    )
    held = _scrubbed_tails.get(key)
    if held is not None:
        return held
    scrubbed = value_scrub.scrub(text, aliases)
    prior = scrubbed if earlier == aliases else value_scrub.scrub(text, earlier)
    tail = TAIL_WITHHELD
    if scrubbed.complete and prior.complete:
        whole = redaction_output.redact_output(
            text, scrubbed.text, earlier=prior.text, tail_limit=TOOL_REPORT_TAIL_CHARS
        )
        # Each list reads the same text, so none can take a part of another's values.
        echoed, last = (
            value_scrub.scrub(whole, more) if more else value_scrub.Scrubbed(whole, complete=True)
            for more in (added, late)
        )
        logins = value_scrub.late_scrub(whole, (), nested)
        if nested and whole.startswith(_SECRET_MARKER):
            uncut = value_scrub.late_scrub(text, (), nested)
            shown = redaction_output.before_cut(text, whole, uncut.text)
            logins = value_scrub.joined(whole, logins, uncut._replace(text=shown))
        if echoed.complete and last.complete and logins.complete:
            tail = redaction_rows.HEADERS.cover_tail(
                whole,
                TOOL_REPORT_TAIL_CHARS,
                text,
                echoed.text,
                last.text,
                logins.text,
                read=redaction_rows.sent_tail,
            )
    _scrubbed_tails.put(key, tail)
    return tail


def _call_tail(tails: dict[str, str], text: str, values: Iterable[str]) -> str:
    """`_scrubbed_tail` of one call's output, scrubbed once however many runs read it. Keyed by
    the text, because a check reads it with Claude Code's trailer removed and a command does not.
    """
    if text not in tails:
        tails[text] = _scrubbed_tail(text, values)
    return tails[text]


SUBAGENT_WORKER = "subagent"
