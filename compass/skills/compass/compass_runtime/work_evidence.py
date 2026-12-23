"""The work a session records: dispatches, subagent results and Pi checks and changes."""

from __future__ import annotations

import json
import os
import re
import shlex
from typing import TYPE_CHECKING, Any

from . import check_results, record_text, shell_calls, spacedock, tool_entries, tool_tally
from . import io as runtime_io
from .redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from .config import RuntimeConfig


_TASK_DIRECTIVE_RE = re.compile(
    r"^(?:add|append|build|compare|create|design|diagnose|fix|implement|inspect|make|"
    r"prepare|remove|replace|review|revise|run|test|update|verify|write)\b",
    re.IGNORECASE,
)
_DISPATCH_BUILD_RE = re.compile(r"^\s*spacedock\s+dispatch\s+build(?:\s+(.*))?$", re.IGNORECASE)
_DISPATCH_VALUE_OPTIONS = {
    "--entity-path",
    "--checklist-file",
    "--host",
    "--stage",
    "--workflow-dir",
}
_CODEX_ENSIGN_TASK_RE = re.compile(r"^(?:spacedock_ensign_)?([a-z0-9][a-z0-9_-]*?)(?:_cycle\d+)?$")


def _task_assignment(text: str, artifact: str) -> str:
    """Select the current task directive, not a preceding status sentence."""
    if artifact:
        return ""
    candidates: list[tuple[int, int, str]] = []
    for index, raw in enumerate(text.splitlines()):
        line = raw.strip().lstrip("#*- ").strip()
        if not line or line.startswith(("```", "Message Type:", "Task name:", "Sender:")):
            continue
        task_match = re.match(r"^Task:\s*(.+)$", line, re.IGNORECASE)
        if task_match:
            candidates.append((4, index, task_match.group(1)))
            continue
        if _TASK_DIRECTIVE_RE.match(line):
            priority = 5 if "stage report" in line.casefold() else 3
            candidates.append((priority, index, line))
    if candidates:
        _priority, _index, chosen = max(candidates, key=lambda item: (item[0], -item[1]))
        return record_text._semantic_line(chosen, record_text.MAX_SEMANTIC_LINE)  # noqa: SLF001
    return record_text._semantic_line(text, record_text.MAX_SEMANTIC_LINE)  # noqa: SLF001


def _dispatch_tokens(command_line: str) -> list[str] | None:
    """The dispatch's own arguments: those before the first shell command boundary."""
    match = _DISPATCH_BUILD_RE.match(command_line)
    if match is None:
        return None
    try:
        tokens = shlex.split(match.group(1) or "")
    except ValueError:
        return None
    index = 0
    while index < len(tokens):
        part = tokens[index]
        if part in {"|", "&&", ";"} or part.startswith((">", "1>", "2>")):
            return tokens[:index]
        index += 2 if part in _DISPATCH_VALUE_OPTIONS else 1
    return tokens


def _dispatch_identity(command_line: str) -> tuple[str, str, str] | None:
    tokens = _dispatch_tokens(command_line)
    return None if tokens is None else _dispatch_argument_identity(tokens)


def _dispatch_advances(command_line: str) -> bool:
    # Only this dispatch's own flags: a later `&& ... --advance` names another worker's file.
    return "--advance" in (_dispatch_tokens(command_line) or [])


def _dispatch_argument_identity(tokens: list[str]) -> tuple[str, str, str] | None:
    slug = ""
    stage = ""
    workflow_binding = ""
    index = 0
    while index < len(tokens):
        part = tokens[index]
        if part in _DISPATCH_VALUE_OPTIONS:
            value = tokens[index + 1] if index + 1 < len(tokens) else ""
            if part == "--stage" and spacedock.SD_STAGE_RE.fullmatch(value):
                stage = value
            elif part == "--workflow-dir":
                workflow_binding = value
            elif part == "--entity-path":
                candidate = os.path.basename(value).removesuffix(".md")
                if spacedock.SD_STAGE_RE.fullmatch(candidate):
                    slug = candidate
            index += 2
            continue
        if part.startswith("-"):
            index += 1
            continue
        if not slug and spacedock.SD_STAGE_RE.fullmatch(part):
            slug = part
        index += 1
    return (workflow_binding, slug, stage) if slug else None


def _subagent_tasks(arguments: dict[str, Any]) -> list[str]:
    tasks: list[str] = []
    task = arguments.get("task")
    if isinstance(task, str) and task.strip():
        tasks.append(task)
    batch = arguments.get("tasks")
    if isinstance(batch, list):
        for item in batch:
            if not isinstance(item, dict):
                continue
            value = item.get("task")
            if isinstance(value, str) and value.strip():
                tasks.append(value)
    return tasks


def _dispatch_artifact(text: str) -> str:
    for directory in spacedock.dispatch_directories():
        pattern = re.escape(directory + "/") + r"[A-Za-z0-9][A-Za-z0-9._-]*\.md"
        for match in re.finditer(pattern, text):
            if spacedock.dispatch_artifact_identity(match.group(0)) is not None:
                return match.group(0)
    return ""


def _read_dispatch_artifact(artifact: str) -> str:
    """Decoded text through `spacedock.read_dispatch_artifact`, the one checked reader."""
    return spacedock.read_dispatch_artifact(artifact).decode("utf-8", "replace")


def _dispatch_file_assignment(artifact: str) -> str:
    """Read the bounded human work title from one exact dispatch artifact."""
    if spacedock.dispatch_artifact_identity(artifact) is None:
        return ""
    prefix = "You are working on:"
    for raw in _read_dispatch_artifact(artifact).splitlines()[:40]:
        line = raw.strip()
        if line.startswith(prefix):
            return redaction_rows.safe_text(
                line[len(prefix) :].strip(), record_text.MAX_SEMANTIC_LINE
            )
    return ""


def _subagent_specs(arguments: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    specs: list[tuple[str, str, str, str]] = []
    task = arguments.get("task")
    if isinstance(task, str) and task.strip():
        contributor = arguments.get("agent") or arguments.get("name") or ""
        binding = arguments.get("work_item") or arguments.get("task_id") or ""
        specs.append((task, str(contributor), str(binding), _dispatch_artifact(task)))
    batch = arguments.get("tasks")
    if isinstance(batch, list):
        for item in batch:
            if not isinstance(item, dict):
                continue
            value = item.get("task")
            if not isinstance(value, str) or not value.strip():
                continue
            contributor = item.get("agent") or item.get("name") or ""
            binding = item.get("work_item") or item.get("task_id") or ""
            specs.append((value, str(contributor), str(binding), _dispatch_artifact(value)))
    return specs


def _work_records(
    config: RuntimeConfig,
    transcript_path: str,
    *,
    max_bytes: int | None = None,
    follow_links: bool = False,
) -> list[dict[str, Any]]:
    transcript: list[dict[str, Any]] = []
    bounded = list(
        runtime_io.reverse_lines(
            config,
            transcript_path,
            max_bytes=max_bytes or config.turn_scan_max_bytes,
            follow_links=follow_links,
        )
    )
    for raw_bytes in reversed(bounded):
        raw = raw_bytes.decode("utf-8", "replace")
        if not raw or not raw.lstrip().startswith("{"):
            continue
        try:
            record = json.loads(raw)
        except (ValueError, json.JSONDecodeError, RecursionError):
            continue
        if isinstance(record, dict):
            transcript.append(record)
    return transcript


def _result_text(message: dict[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return redaction_rows.safe_text(content, 16_000)
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and isinstance(block.get("text"), str):
            parts.append(block["text"])
    return redaction_rows.safe_text("\n".join(parts), 16_000)


def _paired_results(transcript: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    results: dict[str, dict[str, Any]] = {}
    for record in transcript:
        message = record.get("message")
        if not isinstance(message, dict) or message.get("role") != "toolResult":
            continue
        call_id = message.get("toolCallId")
        if isinstance(call_id, str):
            results[call_id] = {
                "succeeded": message.get("isError") is not True,
                "is_error": message.get("isError"),
                "text": _result_text(message),
                "at": record_text._record_timestamp(record),  # noqa: SLF001
                **_pi_status(message),
            }
    return results


# Pi 0.87.1's bash tool throws on a nonzero exit, a timeout, an abort and a
# missing exit code, and appends exactly one of these lines after any
# truncation notice; the agent loop then sets `isError`. Measured in
# docs/captures/pi/validation-results-0.87.1-macos.jsonl: `isError` was set on
# exactly the runs that carried one, and every nonzero exit carried the first.
_PI_EXITED_RE = re.compile(r"(?:\A|\n\n)Command exited with code ([1-9]\d*)\Z")
_PI_STOPPED_RE = re.compile(
    r"(?:\A|\n\n)(?:Command timed out after \d+ seconds|Command aborted"
    r"|Command terminated without an exit code)\Z"
)


def _pi_status(message: dict[str, Any]) -> dict[str, Any]:
    """The call's status line, and the output tail before it.

    Read from the whole text rather than `_result_text`, which keeps the head:
    Pi's own truncation keeps the tail, and both the summary and the status
    line sit at the end.
    """
    content = message.get("content")
    blocks = content if isinstance(content, list) else [content]
    text = "\n".join(
        block if isinstance(block, str) else str(block.get("text"))
        for block in blocks
        if isinstance(block, str)
        or (isinstance(block, dict) and isinstance(block.get("text"), str))
    )
    status, body = "", text
    if (found := _PI_EXITED_RE.search(text)) is not None:
        status, body = "exited", text[: found.start()]
    elif (found := _PI_STOPPED_RE.search(text)) is not None:
        status, body = "stopped", text[: found.start()]
    return {
        "status": status,
        "tail": redaction_rows.redact_secrets(body)[-check_results.TOOL_REPORT_TAIL_CHARS :],
    }


def _dispatch_count(command: str) -> int:
    return sum(_dispatch_identity(line) is not None for line in command.splitlines())


def _dispatch_events(
    command: str,
    *,
    at: float,
    result: dict[str, Any] | None,
    harness: str,
    sid: str,
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for command_line in command.splitlines():
        identity = _dispatch_identity(command_line)
        if identity is None:
            continue
        workflow_binding, slug, stage = identity
        title = slug + (f" → {stage}" if stage else " dispatched")
        suffix = "-advance" if stage and _dispatch_advances(command_line) else ""
        candidates = spacedock.dispatch_candidates(f"{slug}-{stage}{suffix}")
        events.append(
            {
                "at": at,
                "kind": "prepared_dispatch",
                "phase": "Spacedock dispatch preparation",
                "title": title,
                "source": "Pi bash tool call"
                + (" and paired result" if result is not None else ""),
                "harness": harness,
                "sid": sid,
                "entity": slug,
                "workflow_binding": workflow_binding,
                "stage": stage,
                "dispatch_artifact": candidates[0] if stage and candidates else "",
                "dispatch_artifacts": list(candidates) if stage else [],
                "dispatch_artifact_prefixes": (
                    [path.removesuffix(".md") for path in candidates] if not stage else []
                ),
                "succeeded": result.get("succeeded") if result is not None else None,
            }
        )
    return events


# Counts only; which result a run had is `_ToolReportTally._outcome`'s to say.
_PI_FAILED_COUNT_RE = re.compile(r"\b([1-9]\d*) failed\b|^\u2139 fail ([1-9]\d*)\s*$", re.MULTILINE)
_PI_PASSED_COUNT_RE = re.compile(r"\b([1-9]\d*) passed\b|^\u2139 pass ([1-9]\d*)\s*$", re.MULTILINE)
_PI_READ_ONLY_TOOLS = frozenset({"read", "grep", "find", "ls"})


def _pi_flag(result: Mapping[str, Any]) -> bool | None:
    """What Pi's error flag says about the call, as the 0.87.1 capture shows it.

    A clear flag is an exit of 0 for the whole call. A set flag with the
    exit line is a nonzero exit. Anything else flagged is not an exit: `None`.
    So is a flag that is not set beside Pi's own exit line: a `tool_result`
    extension may clear it on a call that threw, and the capture shows the two
    only agreeing.
    """
    if result.get("status") == "exited":
        return True if result.get("is_error") is True else None
    if result.get("is_error") is False:
        return False
    return None


def _pi_count(pattern: re.Pattern[str], tail: str) -> int:
    found = pattern.search(tail)
    return int(next(group for group in found.groups() if group)) if found else 0


def _checks_word(count: int) -> str:
    return "check" if count == 1 else "checks"


def _pi_check_title(result: str, *, failed: int, passed: int) -> str:
    if result == "failed":
        return (
            f"{failed} validation {_checks_word(failed)} failed" if failed else "Validation failed"
        )
    if result == "passed":
        return (
            f"{passed} validation {_checks_word(passed)} passed" if passed else "Validation passed"
        )
    return "Validation ran, result not recorded"


def _pi_outcome(
    call: shell_calls._ShellCall,
    index: int,
    *,
    rtk: bool,
    tail: str,
    result: dict[str, Any] | None,
    flag: bool | None,
    attributable: bool,
    all_and: bool,
) -> tuple[str, str, str]:
    """One Pi check's outcome, its source, and the token for a result a rule withheld.

    The reason is read before the caller's exit-line override, which only turns a pass into
    "not-recorded": a withheld result is never the override's, so it keeps its token.
    """
    if result is None or call.background(index) or call.unestablished(index) or call.negated(index):
        return "not-recorded", "", ""
    if flag is None and result.get("status") == "stopped":
        return "not-recorded", "", ""
    flag_result = check_results._flag_result(  # noqa: SLF001
        flag,
        last=index == len(call.parts) - 1,
        all_and=all_and,
        alone=len(call.meaningful) == 1,
    )
    outcome, source = tool_tally._ToolReportTally._outcome(  # noqa: SLF001 - one rule, both harnesses
        tail,
        rtk=rtk,
        attributable=attributable,
        flag_result=flag_result,
        summary=shell_calls._summary_for(  # noqa: SLF001
            call, index, call.words[index][0], attributable, tail=tail
        ),
        flag_failed=flag is True,
    )
    reason = tool_tally._withheld_reason(  # noqa: SLF001
        call,
        index,
        outcome,
        tail,
        attributable=attributable,
        rtk=rtk,
        flag_result=flag_result,
    )
    return outcome, source, reason


def _pi_check_runs(
    command: str,
    *,
    call_key: str,
    at: float,
    result: dict[str, Any] | None,
    harness: str,
    sid: str,
) -> list[tuple[str, dict[str, Any], shell_calls._ShellCall]]:
    """Each check in one Pi bash call, read by
    [DEC-23](docs/design-reading-a-session.md#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work)'s
    rules, as `(check identity, run, call)`.

    Only a runner on the closed list counts, so no other command's output is
    read as a result. Failure is read first, a zero count is "ran, result not
    recorded", and the flag speaks only as `_pi_flag` reads it.
    """
    if result is not None and result.get("is_error") is True and not result.get("status"):
        # Flagged with no status line: refused or blocked, so the call never ran.
        return []
    call = shell_calls._ShellCall(at, "", {"command": command})  # noqa: SLF001
    if call.unbalanced or not call.checks:
        return []
    flag = _pi_flag(result) if result is not None else None
    tail = str(result.get("tail") or "") if result is not None else ""
    all_and = all(joiner == "&&" for joiner in call.joiners()[:-1])
    attributable = call.output_attributable()
    runs = []
    for index in call.checks:
        words, rtk = call.words[index]
        outcome, source, reason = _pi_outcome(
            call,
            index,
            rtk=rtk,
            tail=tail,
            result=result,
            flag=flag,
            attributable=attributable,
            all_and=all_and,
        )
        if outcome == "passed" and flag is None and result and result.get("status") == "exited":
            # The exit line says the call failed, so no output may say it passed.
            outcome, source = "not-recorded", ""
        failed = _pi_count(_PI_FAILED_COUNT_RE, tail) if attributable else 0
        passed = _pi_count(_PI_PASSED_COUNT_RE, tail) if attributable else 0
        run: dict[str, Any] = {
            "at": at,
            "kind": "outcome",
            "phase": "validation result",
            "title": _pi_check_title(outcome, failed=failed, passed=passed),
            "source": "Pi bash tool call"
            + (" and paired result" if result is not None else ", no result recorded yet"),
            "harness": harness,
            "sid": sid,
            "subject": "check",
            "result": outcome,
            "lineage": f"{call_key}:check:{index}",
            "index": index,
        }
        if source:
            run["result_source"] = source
        if reason:
            run["result_reason"] = reason
        if outcome == "failed" and failed:
            run["checks_failed"] = failed
        if outcome == "passed" and passed:
            run["checks_passed"] = passed
        result_at = result.get("at") if result is not None else None
        if isinstance(result_at, (int, float)):
            run["result_at"] = float(result_at)
        runs.append((check_results._check_identity(call.directories[index], words), run, call))  # noqa: SLF001
    return runs


def _pi_changes(block: dict[str, Any]) -> bool:
    """Whether one Pi tool call may have changed files: any tool but the four
    Pi 0.87.1 ships that only read, or a bash call that is not on the closed
    read-only list.

    Unknown tools count as changes, `powershell` and extension tools included,
    because a pass a write followed is not current, and the cost of guessing
    wrong the other way is a false consistent.
    """
    name = block.get("name")
    if name != "bash":
        return name not in _PI_READ_ONLY_TOOLS
    command = _call_arguments(block).get("command")
    return (
        isinstance(command, str) and shell_calls._ShellCall(0.0, "", {"command": command}).changes()  # noqa: SLF001
    )


def _latest_pi_checks(
    runs: list[tuple[str, dict[str, Any], shell_calls._ShellCall, int]], changing: list[bool]
) -> list[dict[str, Any]]:
    """The latest run of each check, as Claude Code's record lists them, with
    whether a failure came earlier and whether a change followed.

    One run per check rather than every run: the levels read the latest run of
    a check, and an earlier failure the same check since passed is not a
    failing check.
    """
    by_check: dict[str, list[tuple[dict[str, Any], shell_calls._ShellCall, int]]] = {}
    for identity, run, call, seq in runs:
        by_check.setdefault(identity, []).append((run, call, seq))
    latest: list[dict[str, Any]] = []
    for history in by_check.values():
        order = max(
            range(len(history)),
            key=lambda i: (check_results._evidence_at(history[i][0]), i),  # noqa: SLF001
        )
        run, call, seq = history[order]
        index = run.pop("index")
        in_call = any(i > index for i in (*call.fixers, *call.changing_others, *call.substituted))
        edited_later = any(changing[s] for s in range(seq + 1, len(changing)))
        run["earlier_failed"] = any(
            other["result"] == "failed" for i, (other, _c, _s) in enumerate(history) if i != order
        )
        unrecorded = tool_entries._earlier_unrecorded_ats(  # noqa: SLF001
            [entry for entry, _c, _s in history], order
        )
        if unrecorded:
            run["earlier_unrecorded_ats"] = unrecorded
        run["changed_after"] = in_call or edited_later
        run["before_last_change"] = run["result"] == "passed" and (
            any(i >= index for i in call.fixers) or edited_later
        )
        for other, _call, _seq in history:
            other.pop("index", None)
        latest.append(run)
    return latest


def _subagent_category(combined: str) -> str:
    if re.match(r"^(?:review|inspect)\b", combined):
        return (
            "Implementation review completed"
            if "implementation" in combined
            else "Technical review completed"
        )
    if re.match(r"^implement\b", combined):
        return "Implementation pass completed"
    if re.match(r"^(?:design|write\b.*\bdesign)\b", combined):
        return "Design result produced"
    if re.match(r"^(?:perform\s+)?(?:independent\s+)?acceptance\b", combined):
        return "Independent acceptance completed"
    return ""


def _subagent_result_counts(text: str, tasks: list[str]) -> tuple[int, int]:
    completed = re.search(r"(?:children|tasks?):\s*(\d+)\s+completed", text, re.IGNORECASE)
    failed = re.search(r"(\d+)\s+failed", text, re.IGNORECASE)
    completed_count = int(completed.group(1)) if completed else len(tasks)
    failed_count = int(failed.group(1)) if failed else 0
    return completed_count, failed_count


def _subagent_has_substantive_review(result: Mapping[str, Any]) -> bool:
    for key in ("review_findings", "findings"):
        findings = result.get(key)
        if isinstance(findings, list) and any(
            isinstance(finding, str) and finding.strip() for finding in findings
        ):
            return True
    text = str(result.get("text", ""))
    match = re.search(r"(?im)^\s*review changed the course\s*:\s*$", text)
    if match is None:
        return False
    return any(
        re.match(r"^\s*[-*]\s+\S", line)
        for line in text[match.end() :].splitlines()
        if line.strip()
    )


def _subagent_result_title(tasks: list[str], result: dict[str, Any]) -> str:
    if _subagent_result_pending(result):
        return ""
    text = str(result.get("text", ""))
    lowered = text.casefold()
    if "acceptance cannot be requested explicitly" in lowered or (
        "cannot supply" in lowered and "reviewer result" in lowered
    ):
        return ""
    combined = " ".join(tasks).casefold()
    if result.get("succeeded") is not True:
        return "Independent acceptance was unavailable" if "acceptance" in combined else ""
    title = _subagent_category(combined)
    if not title:
        return ""
    if re.match(r"^(?:review|inspect)\b", combined):
        return title if _subagent_has_substantive_review(result) else "Review call returned"
    contributors, failures = _subagent_result_counts(text, tasks)
    if contributors > 1:
        title += f" by {contributors} contributors"
    if failures:
        title += f" with {failures} contributor failure"
        if failures != 1:
            title += "s"
    return title


def _subagent_result_pending(result: dict[str, Any]) -> bool:
    text = str(result.get("text", "")).casefold()
    return any(marker in text for marker in ("detached", "running in the background"))


def _subagent_events(
    arguments: dict[str, Any],
    *,
    call_key: str,
    at: float,
    result: dict[str, Any] | None,
    harness: str,
    sid: str,
) -> list[dict[str, Any]]:
    specs = _subagent_specs(arguments)
    tasks = [spec[0] for spec in specs]
    if not specs:
        return []
    rows: list[dict[str, Any]] = []
    for index, (task, contributor, binding, artifact) in enumerate(specs):
        assignment = _task_assignment(task, artifact)
        title = assignment or record_text._semantic_line(task, record_text.MAX_SEMANTIC_LINE)  # noqa: SLF001
        if not title:
            continue
        rows.append(
            {
                "at": at,
                "kind": "task_started",
                "phase": "ordinary subagent task",
                "title": title,
                "source": "Pi subagent task label",
                "harness": harness,
                "sid": sid,
                "lineage": f"{call_key}:{index}",
                "work_item_binding": binding,
                "contributor_ref": contributor,
                "dispatch_artifact": artifact,
                "assignment": assignment,
                "worker_kind": "ensign" if artifact else "subagent",
                "stage": "started",
            }
        )
    if result is None or _subagent_result_pending(result):
        return rows
    result_title = _subagent_result_title(tasks, result)
    result_at = result.get("at")
    outcome_at = float(result_at) if isinstance(result_at, (int, float)) else at
    text = str(result.get("text", ""))
    completed = re.search(r"(?:children|tasks?):\s*(\d+)\s+completed", text, re.IGNORECASE)
    failed = re.search(r"(\d+)\s+failed", text, re.IGNORECASE)
    complete_count = int(completed.group(1)) if completed else len(tasks)
    failure_count = int(failed.group(1)) if failed else 0
    if len(tasks) == 1 or (complete_count == len(tasks) and failure_count == 0):
        for index, (task, contributor, binding, artifact) in enumerate(specs):
            item_title = result_title or _subagent_result_title([task], result)
            if not item_title and artifact and result.get("succeeded") is True:
                item_title = "Dispatch result returned"
            if not item_title:
                continue
            rows.append(
                {
                    "at": outcome_at,
                    "kind": "task_result",
                    "phase": "ordinary subagent result",
                    "title": item_title,
                    "source": "Pi subagent task label and paired result",
                    "harness": harness,
                    "sid": sid,
                    "lineage": f"{call_key}:{index}",
                    "work_item_binding": binding,
                    "contributor_ref": contributor,
                    "dispatch_artifact": artifact,
                    "assignment": _task_assignment(task, artifact),
                    "worker_kind": "ensign" if artifact else "subagent",
                    "stage": "completed",
                }
            )
    elif result_title:
        rows.append(
            {
                "at": outcome_at,
                "kind": "outcome",
                "phase": "ordinary subagent batch result",
                "title": result_title,
                "source": "Pi subagent batch call and paired result",
                "harness": harness,
                "sid": sid,
                "contributors": len(tasks),
            }
        )
    return rows


def _call_arguments(block: dict[str, Any]) -> dict[str, Any]:
    """A Pi tool call's arguments: the one read `_tool_call_events` and the
    check reader share, so SECURITY.md's count of input reads holds."""
    arguments = block.get("arguments")
    return arguments if isinstance(arguments, dict) else {}


def _tool_call_events(
    block: dict[str, Any],
    *,
    at: float,
    results: dict[str, dict[str, Any]],
    harness: str,
    sid: str,
) -> list[dict[str, Any]]:
    call_id = block.get("id")
    call_key = call_id if isinstance(call_id, str) else ""
    args = _call_arguments(block)
    result = results.get(call_key)
    if block.get("name") == "bash":
        command = args.get("command")
        return _dispatch_events(
            command if isinstance(command, str) else "",
            at=at,
            result=result,
            harness=harness,
            sid=sid,
        )
    if block.get("name") != "subagent":
        return []
    return _subagent_events(
        args,
        call_key=call_key,
        at=at,
        result=result,
        harness=harness,
        sid=sid,
    )


def _tool_support(
    block: dict[str, Any], results: dict[str, dict[str, Any]]
) -> dict[str, int] | None:
    name = block.get("name")
    if name not in {"bash", "subagent"}:
        return None
    support = {"tool_calls": 1, "dispatch_builds": 0, "subagent_calls": 0, "pending_subagents": 0}
    arguments = block.get("arguments")
    args = arguments if isinstance(arguments, dict) else {}
    if name == "bash" and isinstance(args.get("command"), str):
        support["dispatch_builds"] = _dispatch_count(args["command"])
    if name != "subagent" or not _subagent_tasks(args):
        return support
    support["subagent_calls"] = 1
    call_id = block.get("id")
    pair = results.get(call_id) if isinstance(call_id, str) else None
    pending = pair is None or _subagent_result_pending(pair)
    support["pending_subagents"] = int(pending)
    return support


def _assistant_branch_identity(
    record: dict[str, Any], records_by_id: dict[str, dict[str, Any]]
) -> dict[str, str]:
    record_id = record.get("id")
    parent_id = record.get("parentId")
    if not isinstance(record_id, str) or not record_id:
        return {}
    identity = {"record_id": record_id}
    if isinstance(parent_id, str) and parent_id:
        identity["parent_id"] = parent_id
    branch_id = record_id
    cursor = record
    seen: set[str] = {record_id}
    while True:
        ancestor_id = cursor.get("parentId")
        if not isinstance(ancestor_id, str) or not ancestor_id or ancestor_id in seen:
            return identity
        seen.add(ancestor_id)
        ancestor = records_by_id.get(ancestor_id)
        if ancestor is None:
            return identity
        message = ancestor.get("message")
        if isinstance(message, dict) and message.get("role") == "user":
            identity["turn_id"] = ancestor_id
            identity["branch_id"] = branch_id
            return identity
        branch_id = ancestor_id
        cursor = ancestor


def _assistant_tool_calls(
    transcript: list[dict[str, Any]],
) -> Iterator[tuple[float, dict[str, Any], dict[str, str]]]:
    records_by_id = {
        str(record["id"]): record
        for record in transcript
        if isinstance(record.get("id"), str) and record.get("id")
    }
    for record in transcript:
        message = record.get("message")
        if not isinstance(message, dict) or message.get("role") != "assistant":
            continue
        content = message.get("content")
        at = record_text._record_timestamp(record)  # noqa: SLF001
        if not isinstance(content, list) or at is None:
            continue
        identity = _assistant_branch_identity(record, records_by_id)
        for block in content:
            if isinstance(block, dict) and block.get("type") == "toolCall":
                yield at, block, identity


def _work_evidence(
    config: RuntimeConfig,
    transcript_path: str,
    harness: str,
    sid: str,
    *,
    max_bytes: int | None = None,
    since: float | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Demonstrated Pi results plus counts for suppressed supporting telemetry."""
    stats = {
        "tool_calls": 0,
        "dispatch_builds": 0,
        "subagent_calls": 0,
        "pending_subagents": 0,
        "suppressed_tool_calls": 0,
        "collapsed_contributors": 0,
    }
    if harness != "pi":
        return [], stats
    transcript = _work_records(config, transcript_path, max_bytes=max_bytes)
    results = _paired_results(transcript)

    events: list[dict[str, Any]] = []
    calls = list(_assistant_tool_calls(transcript))
    changing = [_pi_changes(block) for _at, block, _identity in calls]
    check_runs: list[tuple[str, dict[str, Any], shell_calls._ShellCall, int]] = []
    for seq, (at, block, identity) in enumerate(calls):
        support = _tool_support(block, results)
        if support is None:
            continue
        for key, value in support.items():
            stats[key] += value
        found = _tool_call_events(
            block,
            at=at,
            results=results,
            harness=harness,
            sid=sid,
        )
        runs = _pi_bash_check_runs(block, at=at, results=results, harness=harness, sid=sid)
        for check, run, call in runs:
            run.update(identity)
            check_runs.append((check, run, call, seq))
        for event in found:
            event.update(identity)
        found = _with_dispatch_titles(_events_after(found, since))
        events.extend(found)
        if not found and not runs:
            stats["suppressed_tool_calls"] += 1
        for event in found:
            stats["collapsed_contributors"] += max(0, int(event.get("contributors", 1)) - 1)
    # Chosen over the whole bounded read before `since` cuts it, so a run the
    # cut leaves out still supersedes an earlier one.
    events.extend(_events_after(_latest_pi_checks(check_runs, changing), since))
    return events, stats


def _with_dispatch_titles(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for event in found:
        artifact = str(event.get("dispatch_artifact") or "")
        assignment = _dispatch_file_assignment(artifact)
        if assignment:
            event["assignment"] = assignment
            event["source"] = (
                str(event.get("source") or "") + " and bounded dispatch artifact title"
            )
    return found


def _pi_bash_check_runs(
    block: dict[str, Any],
    *,
    at: float,
    results: dict[str, dict[str, Any]],
    harness: str,
    sid: str,
) -> list[tuple[str, dict[str, Any], shell_calls._ShellCall]]:
    command = _call_arguments(block).get("command")
    if block.get("name") != "bash" or not isinstance(command, str):
        return []
    call_id = block.get("id")
    call_key = call_id if isinstance(call_id, str) else ""
    return _pi_check_runs(
        command,
        call_key=call_key,
        at=at,
        result=results.get(call_key),
        harness=harness,
        sid=sid,
    )


def _events_after(events: list[dict[str, Any]], since: float | None) -> list[dict[str, Any]]:
    floor = float(since) if isinstance(since, (int, float)) else float("-inf")
    return [event for event in events if float(event.get("at") or 0) >= floor]


def work_events(
    config: RuntimeConfig,
    transcript_path: str,
    harness: str,
    sid: str,
) -> list[dict[str, Any]]:
    """Demonstrated Pi results; supporting tool and lifecycle facts stay suppressed."""
    return _work_evidence(config, transcript_path, harness, sid)[0]
