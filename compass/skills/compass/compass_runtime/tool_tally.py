"""The tally of one transcript's tool calls, and the entries listed from it."""

from __future__ import annotations

import hashlib
import os
import re
from typing import TYPE_CHECKING, Any

from . import (
    check_results,
    ci_read,
    command_reads,
    project_scripts,
    record_text,
    shell_calls,
    shell_lexer,
    tool_entries,
    value_scrub,
)
from .check_results import _EXITED_RE, _FAILURE_MARKER, _SUMMARY_FAILED, _CheckResults
from .redaction import rows as redaction_rows
from .shell_checks import _always_zero
from .tool_entries import (
    _CLAUDE_EDGES,
    _CODEX_EDGES,
    _COMMAND_FAILED_RANK,
    _COMMAND_RANK,
    _MOVED_TO_BACKGROUND_RE,
    _PR_RANK,
    _PR_URL_RE,
    _RESULT_ORDER,
    _SKILL_NAME_RE,
    _SKILL_RANK,
    _WRITE_RANK,
    _Listing,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from .check_results import _Result
    from .shell_checks import _Part
    from .tool_entries import _Edges


def _withheld_reason(
    call: shell_calls._ShellCall,
    index: int,
    outcome: str,
    tail: str,
    *,
    attributable: bool,
    rtk: bool,
    flag_result: str,
) -> str:
    """The token for a check whose result a rule withheld, or "" where none did.

    A rule withholds a result only when lifting it would publish one, so a
    check the flag or the output's own wording already leaves unrecorded is
    never blamed on attribution.
    """
    if outcome != "not-recorded" or attributable:
        return ""
    # The same read with attribution lifted: if that still withholds, the rule is not the cause.
    lifted, _source = _ToolReportTally._outcome(  # noqa: SLF001 - one rule, both harnesses
        tail, rtk=rtk, attributable=True, flag_result=flag_result
    )
    return call.unattributed_reason(index) if lifted != "not-recorded" else ""


def _has_task_id(found: _Result | None) -> bool:
    """Whether a launch's result names a background task, which Claude Code watches to its end."""
    meta = found.meta if found is not None else None
    return meta is not None and isinstance(meta.get("backgroundTaskId"), str)


class _KeptValues(dict[str, None]):
    """The newest masked values, within the scrub's bounds. A dict keeps the order a set loses,
    so the cap can drop the oldest."""

    mass = 0

    def keep(self, values: Iterable[str]) -> bool:
        """Add a call's masked values as the newest, drop the oldest past the bound, and say
        whether any was dropped.

        A value met again moves to the newest end, so one the agent keeps typing is not the
        first to go. A value too heavy for the whole budget is dropped alone: evicting first
        would empty the set before reaching it. Dropping anything marks the scrub partial: it
        is said, never silent.
        """
        budget = value_scrub.SCRUB_SPELLING_MASS_MAX
        dropped = False
        for value in sorted(values):
            mass = value_scrub.spelling_mass(value)
            if value in self:
                del self[value]
                self.mass -= mass
            if mass > budget:
                dropped = True
                continue
            self[value] = None
            self.mass += mass
        while len(self) > tool_entries.MASKED_VALUES_MAX or self.mass > budget:
            oldest = next(iter(self))
            del self[oldest]
            self.mass -= value_scrub.spelling_mass(oldest)
            dropped = True
        return dropped


class _ToolReportTally:
    """The full scan of one transcript's calls, and the entries chosen from it."""

    def __init__(
        self,
        results: dict[str, _Result],
        session_dir: str,
        declared: project_scripts.Declarations | None = None,
        ci_binding: shell_calls._CiBinding | None = None,
        edges: _Edges = _CLAUDE_EDGES,
    ) -> None:
        self.results = results
        self.edges = edges
        self.compass_calls: frozenset[str] = frozenset()
        # Without one nothing a CI poll names can be bound, so no poll counts.
        self._stream = ""
        self._first_source: dict[str, tuple[str, int]] = {}
        self._background_polls: list[tuple[ci_read.Poll, str]] = []
        self._background_tests = 0
        self._recorded_writes: list[tuple[float, str]] = []
        self.ci_binding = ci_binding
        # The project's own check scripts, as the commit the session began on held them.
        self.declared = declared
        # Where a written path is read from: not a record's `cwd`, which a `cd` moves.
        self.session_dir = session_dir
        self.runs: dict[str, list[dict[str, Any]]] = {}
        # Tier 2 CI reads and tier 3 commands, by identity: separate from `runs` so a command is
        # never counted, merged or ranked as a check.
        self.commands: dict[str, list[dict[str, Any]]] = {}
        self._reversals: dict[str, tuple[float, str]] = {}
        self.launches: dict[str, dict[str, Any]] = {}
        self.last_turn_floor = 0.0
        self.completed_launch_calls: dict[str, float] = {}
        self.explicit_background_calls: set[str] = set()
        # Shell `&` jobs, whose end Claude Code never records: listed and counted as background
        # work, and never reported to a reader as a launch with no recorded completion.
        self.unwatched_calls: set[str] = set()
        self._hash_identities = False
        self._last_added_runs: list[tuple[str, dict[str, Any]]] = []
        # Replay asks for entries after every call of its window. A write or changing command can
        # age every pass, so it empties the whole private, bounded candidate cache. A new check
        # changes its own history and may cover or release another's failure, so each check entry
        # is kept with what it was built from (`_entry_sources`) and rebuilt when that differs.
        # Why, and what was rejected:
        # [the incremental listing](docs/design-reading-a-session.md#what-the-incremental-listing-decided-2026-11-02)  # noqa: E501
        self._entry_cache: dict[str, dict[str, Any]] = {}
        self._entry_sources: dict[str, tuple[tuple[str, int], ...]] = {}
        # Each history's length and its latest run when last asked, by `_entry_cache`'s keys.
        self._latest_at: dict[str, tuple[int, int]] = {}
        self.writes: dict[str, dict[str, Any]] = {}
        # Pull requests Claude Code recorded as created, by repository and number, and the skills
        # a Skill call launched, by name. The first of each is kept: it is when the work was done.
        self.prs: dict[str, dict[str, Any]] = {}
        self.helpers: list[dict[str, Any]] = []
        self.skills: dict[str, dict[str, Any]] = {}
        # The latest delete or move away of each path, for the press alone (`removals`).
        self.removed: dict[str, dict[str, Any]] = {}
        # Every value any shell call masked, oldest first, for the press's explanation scrub.
        self.masked_values = _KeptValues()
        # The request header values, which the scrub searches for after the rest. Their own bound,
        # so that a run of headers never pushes an older value out.
        self.masked_added = _KeptValues()
        self.masked_late = _KeptValues()
        self.masked_nested = _KeptValues()
        self.masked_values_partial = False
        # (time, call id) of every recorded write and fixer run. A pass is aged
        # by one from another call at or after its own time, since recorded
        # time cannot order two calls that share it (DRC-4709); its own call is
        # ordered by segment instead (`fixes`, `changes_later_in_call`), which
        # is what keeps `black . && pytest` current.
        self.write_calls: list[tuple[float, str]] = []
        # Codex alone: when each call ended, by call id. A change is dated by its end there and a
        # check by its start, so a change still running when a pass began ages it (`_changed_at`).
        self.change_ends: Mapping[str, float] = {}
        self._newest_writes: tuple[int, tuple[tuple[float, str], ...]] = (0, ())
        # Order of the shell calls that ran, and which of them may change files,
        # for the press alone (`changed_after`); layer 1's fields are untouched.
        self.shell_seq = 0
        self.changing_seqs: list[int] = []
        # The reads-from horizon (`_tally_of`): a pass called before it may
        # lack a complete read of later work; no change is established by it.
        self.reads_from: float | None = None
        self.named_unread = False
        self.parent_failed = False
        self.orphan_unread = False
        self.scan: dict[str, Any] = {
            "last_changing_command_at": None,
            **({"reader_checks_written": True} if declared and declared.listed_written else {}),
            **dict.fromkeys(
                (
                    "shell_calls", "check_runs", "distinct_checks", "other_commands",
                    "read_only_commands", "background", "background_checks", "unknown_flags",
                    "written_paths", "outside_paths", "write_attempts", "not_run",
                    "failed", "passed", "not_recorded",
                    "listed", "more", "subagent_transcripts", "subagent_transcripts_unread",
                    "pull_requests", "skills_used",
                    "commands", "command_passed", "command_failed", "command_not_recorded",
                    "ci_passed", "ci_failed", "ci_not_recorded",
                ),
                0,
            ),
        }  # fmt: skip

    def _remember_source(self, key: str, call_id: str, *, confirmed: bool = False) -> None:
        # A pending write or PR has no slot. At equal times its first
        # successful result must follow everything already numbered.
        position = 0
        if isinstance(self.results, _CheckResults):
            kind = "tool_result" if confirmed else "tool_use"
            position = self.results.order.get((self._stream, call_id, kind), 0)
        source = (self._stream, position)
        first = self._first_source.setdefault(key, source)
        if first[0] == self._stream and position < first[1]:
            self._first_source[key] = source

    def add(
        self,
        at: float,
        cwd: str,
        call_id: str,
        name: str,
        tool_input: dict[str, Any],
        worker: str = "",
    ) -> None:
        # The merged call carries stream identity for launch pairing, while
        # published checks retain their existing generic worker label.
        self._stream = stream = worker
        worker = check_results.SUBAGENT_WORKER if worker else ""
        self._last_added_runs.clear()
        changes_before = (len(self.write_calls), len(self.changing_seqs))
        if name in self.edges.write_tools:
            self._add_write(at, cwd, call_id, name, tool_input, worker)
        elif name == tool_entries.CODEX_UNREAD_TOOL and self.edges is _CODEX_EDGES:
            self._add_unread(at, call_id)
        elif name == "Bash":
            self._add_shell(at, cwd, call_id, tool_input, worker, stream)
            self._add_pull_request(at, call_id, worker)
        elif name == "Skill":
            self._add_skill(at, call_id, tool_input, worker)
        elif name in {"Agent", "Task", "Monitor"} and tool_input.get("run_in_background") is True:
            found = self.results.get(tool_entries._launch_record_id(call_id, stream or "parent"))  # noqa: SLF001
            if found is None or found.block.get("is_error") is not True:
                self._add_launch(at, call_id, name, 1, worker, stream)
        if changes_before != (len(self.write_calls), len(self.changing_seqs)):
            self._entry_cache.clear()

    def _add_unread(self, at: float, call_id: str) -> None:
        """A call whose effect on files is not read: it ages every earlier pass, publishing nothing.

        The ruling's Pi rule, applied to Codex: guessing that an unknown tool only reads is what
        would produce a false `consistent`.
        [amendment](docs/design-reading-a-session.md#amended-2026-10-30-owner-dec-23-applied-to-codex)
        """
        self.scan["unread_calls"] = self.scan.get("unread_calls", 0) + 1
        self.write_calls.append((self._changed_at(at, call_id), call_id))
        self.shell_seq += 1
        self.changing_seqs.append(self.shell_seq)
        self._note_change(at, call_id)

    def _changed_at(self, at: float, call_id: str) -> float:
        """When a call's change is dated: its start on Claude Code, and its end on Codex.

        Codex writes a call only once it ends, and two of its calls can overlap: a `sed -i` begun a
        second before a pass and ended twenty after it changed files the pass ran against, which its
        start alone would order before the pass. Dating a change by its start and a check by its end
        would trade that for the opposite error, a change made while the check ran read as earlier.
        """
        return self.change_ends.get(call_id, at) if self.edges is _CODEX_EDGES else at

    def _note_change(self, at: float, call_id: str) -> None:
        changed = self._changed_at(at, call_id)
        previous = self.scan["last_changing_command_at"]
        # Codex's calls are ordered by start, so a later one may have ended first.
        if self.edges is _CODEX_EDGES and previous is not None:
            changed = max(previous, changed)
        self.scan["last_changing_command_at"] = changed

    def _add_pull_request(self, at: float, call_id: str, worker: str) -> None:
        """A pull request Claude Code says a ran Bash call created.

        Read from the result's structured `gitOperation.pr` alone, never the command or its output.
        """
        found = self.results.get(call_id)
        if (
            not self.edges.git_operation
            or found is None
            or found.block.get("is_error") is True
            or found.meta is None
        ):
            return
        operation = found.meta.get("gitOperation")
        pr = operation.get("pr") if isinstance(operation, dict) else None
        if not isinstance(pr, dict):
            return
        url = pr.get("url")
        matched = _PR_URL_RE.fullmatch(url) if isinstance(url, str) else None
        if (
            matched is None
            or pr.get("action") != "created"
            or pr.get("number") != int(matched["number"])
            # `.` and `..` are path steps, not names: nothing is built from them.
            or any(set(part) == {"."} for part in matched["repo"].split("/"))
        ):
            return
        key = f"{matched['repo']}#{matched['number']}"
        self._remember_source(f"pr:{key}", call_id, confirmed=True)
        self.prs.setdefault(
            key,
            {
                "at": found.at if found.at is not None else at,
                "record_id": call_id,
                "title": key,
                "repository": matched["repo"],
                "number": int(matched["number"]),
                "url": f"https://github.com/{matched['repo']}/pull/{matched['number']}",
                "worker": worker,
            },
        )

    def _add_skill(self, at: float, call_id: str, tool_input: dict[str, Any], worker: str) -> None:
        """A skill a Skill call launched: its name, never its arguments."""
        found = self.results.get(call_id)
        name = tool_input.get("skill")
        if (
            found is None
            or found.block.get("is_error") is True
            or not isinstance(name, str)
            or _SKILL_NAME_RE.fullmatch(name) is None
        ):
            return
        self._remember_source(f"skill:{name}", call_id, confirmed=True)
        self.skills.setdefault(
            name, {"at": at, "record_id": call_id, "title": name, "worker": worker}
        )

    def _add_launch(
        self,
        at: float,
        call_id: str,
        tool: str,
        count: int,
        worker: str,
        stream: str,
        *,
        explicit_background: bool = False,
        unwatched: bool = False,
    ) -> None:
        raw_id = call_id
        call_id = tool_entries._launch_record_id(call_id, stream)  # noqa: SLF001
        if explicit_background:
            self.explicit_background_calls.add(call_id)
        if unwatched:
            self.unwatched_calls.add(call_id)
        completed = self.completed_launch_calls.get(call_id)
        if count != 1 or (completed is not None and completed < at):
            completed = None
        self._remember_source(f"launch:{call_id}", raw_id)
        self.launches[call_id] = {
            "kind": "background_launch",
            "subject": "launch",
            "at": at,
            "record_id": call_id,
            "title": f"Background {tool} work launched",
            "source": f"Claude {tool} call",
            "count": count,
            "completed_at": completed,
            "last_activity_at": completed or at,
            "activity_seen": False,
            **({"worker_kind": worker} if worker else {}),
        }

    def _add_write(
        self,
        at: float,
        cwd: str,
        call_id: str,
        name: str,
        tool_input: dict[str, Any],
        worker: str,
    ) -> None:
        found = self.results.get(call_id)
        if found is None or found.block.get("is_error") is True:
            # Not established as written (review, 2026-09-24): an attempt.
            self.scan["write_attempts"] += 1
            return
        removed = tool_input.get("removed")
        if name == tool_entries.CODEX_PATCH_TOOL and removed in ("deleted", "moved"):
            # A patch that took a file away changed the work tree: it ages every earlier pass, and
            # is kept for the press's removals alone, never published as written.
            self.write_calls.append((self._changed_at(at, call_id), call_id))
            path = shell_calls._written_path(tool_input.get("file_path"), cwd, self.session_dir)  # noqa: SLF001
            if path is not None:
                self.removed[path] = {"at": at, "record_id": call_id, "kind": removed}
            return
        # A written file ages every earlier pass wherever it is. Only the path is
        # read: never `content`, `old_string`, `new_string` or `edits`.
        self._record_write(
            at,
            call_id,
            name,
            shell_calls._written_path(  # noqa: SLF001
                tool_input.get("file_path") or tool_input.get("notebook_path"),
                cwd,
                self.session_dir,
            ),
            worker,
        )

    def _record_write(
        self, at: float, call_id: str, tool: str, path: str | None, worker: str
    ) -> None:
        changed = self._changed_at(at, call_id)
        self.write_calls.append((changed, call_id))
        # Only the two newest distinct calls matter: a check excludes its own call.
        newest = {cid: end for end, cid in self._recorded_writes}
        newest[call_id] = max(changed, newest.get(call_id, changed))
        self._recorded_writes = sorted(((end, cid) for cid, end in newest.items()), reverse=True)[
            :2
        ]
        if path is None:
            self.scan["outside_paths"] += 1
            return
        self._remember_source(f"write:{path}", call_id, confirmed=tool != "Bash")
        previous = self.writes.get(path)
        self.writes[path] = {
            "at": at,
            "record_id": call_id,
            "tool": tool,
            "worker": worker,
            # The first write of this path, which is where its fixed position sits: the entry is the
            # latest write, so its own time moves each time the file is written again.
            "first_at": min(previous["first_at"], at) if previous else at,
        }

    def _launch_result(self, call_id: str, stream: str) -> tuple[_Result | None, str]:
        """The result a launch is judged by, its own stream's, and that result's text."""
        found = self.results.get(tool_entries._launch_record_id(call_id, stream or "parent"))  # noqa: SLF001
        return found, check_results._tool_result_text(found.block) if found is not None else ""  # noqa: SLF001

    def _add_shell_launch(
        self,
        call: shell_calls._ShellLaunch,
        at: float,
        call_id: str,
        tool_input: dict[str, Any],
        worker: str,
        stream: str,
        answer: tuple[_Result | None, str],
    ) -> bool:
        """Count and list what a Bash call that ran sent to the background, or say it sent nothing.

        The one launch rule, for the whole record and for `_LaunchTally`. `answer` is what
        `_launch_result` gave the caller, which had to read it first.
        """
        found, text = answer
        never_ran = (
            found is not None
            and found.block.get("is_error") is True
            and not self._exited(found, text)
        )
        if never_ran or call.unbalanced or not (count := call.launches()):
            return False
        self.scan["background"] += count
        if self.edges.launches:
            # Paired with its completion from Claude Code's own notifications, which no other
            # harness writes: elsewhere a launch is counted and never listed as unpaired work.
            self._add_launch(
                at,
                call_id,
                "Bash",
                count,
                worker,
                stream,
                explicit_background=tool_input.get("run_in_background") is True,
                # Claude Code gives a call it watches a task id, however it got moved.
                unwatched=not (call.all_background or _has_task_id(found)),
            )
        return True

    def _add_shell(
        self,
        at: float,
        cwd: str,
        call_id: str,
        tool_input: dict[str, Any],
        worker: str,
        stream: str,
    ) -> None:
        found = self.results.get(call_id)
        result = found.block if found is not None else None
        text = check_results._tool_result_text(result) if result is not None else ""  # noqa: SLF001
        launch_found, launch_text = answer = self._launch_result(call_id, stream)
        launch_call = shell_calls._ShellCall(  # noqa: SLF001
            at,
            cwd,
            tool_input,
            moved=self.edges.launches and bool(_MOVED_TO_BACKGROUND_RE.match(launch_text)),
            declared=self.declared,
        )
        if self._add_shell_launch(launch_call, at, call_id, tool_input, worker, stream, answer):
            tests, polls = launch_call.background_checks()
            self._background_tests += tests
            self._background_polls.extend(polls)
        if result is not None and result.get("is_error") is True and not self._exited(found, text):
            # V3: the call never ran, so it is no run and supersedes nothing.
            self.scan["not_run"] += 1
            return
        call = (
            launch_call
            if launch_found is found
            else shell_calls._ShellCall(  # noqa: SLF001
                at,
                cwd,
                tool_input,
                moved=self.edges.launches and bool(_MOVED_TO_BACKGROUND_RE.match(text)),
                declared=self.declared,
            )
        )
        self.shell_seq += 1
        self.masked_values_partial |= self.masked_values.keep(call.masked_values)
        self.masked_values_partial |= self.masked_added.keep(call.masked_values.added)
        self.masked_values_partial |= self.masked_late.keep(call.masked_values.late)
        self.masked_values_partial |= self.masked_nested.keep(call.masked_values.nested)
        changes = call.changes() and (bool(stream) or call_id not in self.compass_calls)
        # On Codex every call that may change files is dated as a change, fixer or not, since a
        # call's order by start cannot place one that overlapped a pass (`_changed_at`).
        dated = changes and self.edges is _CODEX_EDGES
        if changes:
            self.changing_seqs.append(self.shell_seq)
            self._note_change(at, call_id)
        if dated:
            self.write_calls.append((self._changed_at(at, call_id), call_id))
        if call.unbalanced:
            self.scan["not_run"] += 1
            return
        self.scan["shell_calls"] += 1
        if call.fixers and not dated:
            self.write_calls.append((at, call_id))
        self._record_removals(call, at, cwd, call_id, text, result)
        for _index, target, start in call.redirect_writes:
            # Owner, 2026-09-27: published only inside the working directory;
            # a target outside it, or one the shell decides, counts as outside.
            self._record_write(
                at, call_id, "Bash", call.written_path(target, start, cwd, self.session_dir), worker
            )
        foreground = [i for i in call.meaningful if not call.background(i)]
        if foreground and not [i for i in call.checks if i in foreground]:
            self.scan["other_commands"] += 1
            self.scan["read_only_commands"] += not changes
        result_at = found.at if found is not None else None
        # The tail is the whole call's output, so its checks and commands share one scrub of it:
        # once per check multiplied a heavy set's compile and scan by the checks in the call.
        tails: dict[str, str] = {}
        self._add_runs(call, call_id, result, text, result_at, worker, tails)
        self._add_commands(call, call_id, result, text, result_at, worker, tails)

    @staticmethod
    def _exited(found: _Result | None, text: str) -> bool:
        """Whether an error-flagged result is a command that ran and exited nonzero, rather than a
        call that never ran: a structured exit code says so, and on Claude Code its text does."""
        return (found is not None and found.exit_code is not None) or bool(_EXITED_RE.match(text))

    def _record_removals(
        self,
        call: shell_calls._ShellCall,
        at: float,
        cwd: str,
        call_id: str,
        text: str,
        result: dict[str, Any] | None,
    ) -> None:
        """Each path a segment that ran deleted or moved away.

        A call's error flag is its last command's, so an `ls` of the folder just removed marks a
        call whose `rm` worked. The command's own failure is what shows it did not remove: a line
        of the output that begins with its name.
        """
        errored = result is not None and result.get("is_error") is True
        for index, target, kind in call.removals:
            head = call.words[index][0][0]
            if (
                call.background(index)
                or call.unestablished(index)
                or (errored and re.search(rf"(?m)^(?:{re.escape(head)}|fatal|error): ", text))
            ):
                continue
            path = call.written_path(target, index, cwd, self.session_dir)
            if path is not None:
                self.removed[path] = {"at": at, "record_id": call_id, "kind": kind}

    def removals(self) -> tuple[tuple[str, float, str], ...]:
        """(path, time, `deleted` or `moved`) of the latest removal of each path."""
        return tuple(
            sorted(
                ((path, float(row["at"]), str(row["kind"])) for path, row in self.removed.items()),
                key=lambda row: (row[1], row[0]),
            )
        )

    def _add_runs(
        self,
        call: shell_calls._ShellCall,
        call_id: str,
        result: dict[str, Any] | None,
        text: str,
        result_at: float | None,
        worker: str,
        tails: dict[str, str],
    ) -> None:
        flag = result.get("is_error") if result is not None else None
        # Redaction runs over the whole read window before the tail is cut (item 5).
        text = (
            check_results._without_trailer(text)  # noqa: SLF001
            if result is not None and self.edges.trailers
            else text
        )
        tail = check_results._redacted(text)[-check_results.TOOL_REPORT_TAIL_CHARS :]  # noqa: SLF001
        all_and = all(joiner == "&&" for joiner in call.joiners()[:-1])
        found = self.results.get(call_id)
        status_unknown = found is not None and found.status_unknown
        # V8: output speaks for a check only when it is the call's one check,
        # background ones counted, and nothing else in the call may print.
        attributable = call.output_attributable()
        added: dict[int, dict[str, Any]] = {}
        for index in call.checks:
            words, rtk = call.words[index]
            background = call.background(index)
            reason, flag_result = "", ""
            if background:
                outcome, source = "not-recorded", ""
            else:
                self.scan["check_runs"] += 1
                if (
                    result is None
                    or status_unknown
                    or call.unestablished(index)
                    or call.negated(index)
                ):
                    outcome, source = "not-recorded", ""
                else:
                    flag_result = check_results._flag_result(  # noqa: SLF001
                        flag,
                        last=index == len(call.parts) - 1,
                        all_and=all_and,
                        alone=len(call.meaningful) == 1,
                    )
                    outcome, source = self._outcome(
                        tail,
                        rtk=rtk,
                        attributable=attributable,
                        flag_result=flag_result,
                        summary=shell_calls._summary_for(  # noqa: SLF001
                            call,
                            index,
                            words,
                            attributable,
                            tail=text,
                            trailers=self.edges.trailers,
                        ),
                        flag_failed=flag is True,
                    )
                    reason = _withheld_reason(
                        call,
                        index,
                        outcome,
                        tail,
                        attributable=attributable,
                        rtk=rtk,
                        flag_result=flag_result,
                    )
                self.scan["unknown_flags"] += (
                    result is not None and not isinstance(flag, bool) and outcome == "not-recorded"
                )
            identity = check_results._check_identity(  # noqa: SLF001
                call.directories[index],
                words,
                unplaced=f"{worker}:{call_id}:{index}" if not call.placed[index] else "",
            )
            if self._hash_identities:
                identity = hashlib.sha256(identity.encode("utf-8", "replace")).hexdigest()
            self._remember_source(f"check:{identity}", call_id)
            title = shell_lexer._check_line(words, call.parts[index].raw, results=call.redactions)  # noqa: SLF001
            self.runs.setdefault(identity, []).append(
                {
                    "at": call.at,
                    "record_id": call_id,
                    "title": title,
                    "title_n": (
                        0 if call.background(index) else call.title_ordinal(title, identity)
                    ),
                    "segment": index,
                    "result": outcome,
                    "result_source": source,
                    "result_reason": reason,
                    # Whether the check's own pipeline pipes: into the next command, or from the
                    # one before it. A pipe in another command of the same call is not the
                    # check's (review, 2026-10-30). A line about how the check ran is judged from
                    # this (owner, 2026-10-30).
                    "piped": call.parts[index].joiner == "|"
                    or (index > 0 and call.parts[index - 1].joiner == "|"),
                    "recorded": result is not None,
                    # When the result arrived (DRC-4702): it decides the window
                    # and which run is latest, never a change comparison.
                    "result_at": result_at if result is not None and not background else None,
                    "background": background,
                    # Whether the call's output is this one check's own, for the quoted-text test.
                    "attributable": attributable,
                    "listed": index in call.listed_checks,
                    # Held for the press only (`claude_check_tails`); never
                    # copied onto the published entry.
                    "tail": check_results._call_tail(tails, text, call.masked_values)  # noqa: SLF001
                    if result is not None
                    else "",
                    "seq": self.shell_seq,
                    "worker": worker,
                    "coverage": check_results._check_coverage(  # noqa: SLF001
                        call.directories[index], words, worker, call.parts[index].raw
                    )
                    if call.placed[index]
                    else None,
                    "changes_later_in_call": any(
                        i > index
                        for i in (
                            *call.fixers,
                            *call.changing_others,
                            *call.declared_checks,
                            *call.substituted,
                            *(j for j, _target, _at in call.redirect_writes),
                        )
                    ),
                    "later_redirect": any(j > index for j, _target, _at in call.redirect_writes),
                    # V7: a fixer at or after this check in the call ages its pass,
                    # and so does a later check's redirect into a file (review W6).
                    "fixes": any(i >= index for i in call.fixers)
                    or any(j > index for j, _target, _at in call.redirect_writes),
                }
            )
            self._last_added_runs.append((identity, self.runs[identity][-1]))
            added[index] = self.runs[identity][-1]
        if result is not None and not status_unknown:
            shell_calls._chain_passes(call, text, added, trailers=self.edges.trailers)  # noqa: SLF001
            shell_calls._ordered_summaries(call, text, added, trailers=self.edges.trailers)  # noqa: SLF001

    @staticmethod
    def _outcome(
        tail: str,
        *,
        rtk: bool,
        attributable: bool,
        flag_result: str,
        summary: str = "",
        flag_failed: bool = False,
    ) -> tuple[str, str]:
        """By item 2's order, as the review rounds narrowed it: a result that
        cannot be attributed reads "ran, result not recorded".

        `summary` is the last-line result of the check's own runner (`_last_line_summary`),
        given only where `_ShellCall.last_line_may_speak` allows it. It stands in for the
        window, which another command may have printed into.
        """
        if rtk:
            return check_results._rtk_outcome(tail, flag_result)  # noqa: SLF001
        if summary:
            return check_results._summary_outcome(summary, flag_result, flag_failed=flag_failed)  # noqa: SLF001
        failed_summary = bool(_SUMMARY_FAILED.search(tail))
        failure_text = failed_summary or bool(_FAILURE_MARKER.search(tail))
        if flag_result == "passed":
            # V4: only a failure summary overrides a passing flag; a marker, or
            # a run of nothing, only withholds it.
            if failed_summary:
                return ("failed", "summary") if attributable else ("not-recorded", "")
            if failure_text or check_results._ran_nothing(tail):  # noqa: SLF001
                return "not-recorded", ""
        if flag_result:
            return flag_result, "flag"
        from_tail = check_results._tail_result(tail) if attributable else None  # noqa: SLF001
        return from_tail if from_tail is not None else ("not-recorded", "")

    # The tiers, and what cannot fail (item 3):
    # [DEC-29](docs/design-reading-a-session.md#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)  # noqa: E501
    def _add_commands(
        self,
        call: shell_calls._ShellCall,
        call_id: str,
        result: dict[str, Any] | None,
        text: str,
        result_at: float | None,
        worker: str,
        tails: dict[str, str],
    ) -> None:
        """Tier 2 CI reads and tier 3 commands in one call.

        Each foreground segment that is neither a closed-list check nor on the read-only list,
        with the call's exit status where it speaks for it. A segment that cannot fail is never
        listed, and one whose status a later `|| true` or `; exit 0` masks is listed with no
        result and `cannot_fail` set. The same flag rules a check follows read the status.
        """
        flag = result.get("is_error") if result is not None else None
        all_and = all(joiner == "&&" for joiner in call.joiners()[:-1])
        found = self.results.get(call_id)
        if (
            self.edges.git_operation
            and found is not None
            and isinstance(found.meta, dict)
            and found.meta.get("gitOperation")
        ):
            # Claude Code's own structured record of the git operation (a pull request, a push)
            # is the fact: its command line carries free text the record deliberately never does.
            return
        tail = ""
        for index in call.meaningful:
            if index in call.checks or call.background(index):
                continue
            words, _rtk = call.words[index]
            redirected = shell_lexer._output_redirected(call.parts[index].redirects, words)  # noqa: SLF001
            reads_only = call._reads_only(index)  # noqa: SLF001
            ci, poll = call.poll(index) if reads_only else ("", None)
            over_limit = call.parts[index].over_limit
            if (reads_only and not ci) or (not over_limit and _always_zero(words)):
                continue
            outcome, source = "not-recorded", ""
            masked = call.status_masked(index)
            if result is not None and not (
                (found is not None and found.status_unknown)
                or call.unestablished(index)
                or call.negated(index)
                or masked
            ):
                flag_result = check_results._flag_result(  # noqa: SLF001
                    flag,
                    last=index == len(call.parts) - 1,
                    all_and=all_and,
                    alone=len(call.meaningful) == 1,
                )
                if flag_result:
                    outcome, source = flag_result, "flag"
                if (
                    outcome == "passed"
                    and not reads_only
                    and (
                        over_limit
                        or call.parts[index].appends_args
                        or (not redirected and command_reads.excluded_lookup(words))
                    )
                ):
                    outcome, source = "not-recorded", ""
                outcome, source = check_results._ci_outcome(  # noqa: SLF001
                    ci, outcome, source, text, found.exit_code if found is not None else None
                )
            if result is not None:
                tail = check_results._call_tail(tails, text, call.masked_values)  # noqa: SLF001
            identity = check_results._check_identity(  # noqa: SLF001
                call.directories[index],
                [call.parts[index].overflow_title] if over_limit else words,
                unplaced=f"{worker}:{call_id}:{index}" if not call.placed[index] else "",
            )
            if self._hash_identities:
                identity = hashlib.sha256(identity.encode("utf-8", "replace")).hexdigest()
            title = call.parts[index].overflow_title or shell_lexer._command_line(  # noqa: SLF001
                words, call.parts[index].raw, results=call.redactions
            )
            run = {
                "at": call.at,
                "record_id": call_id,
                "title": title,
                "title_n": call.title_ordinal(title, identity),
                "segment": index,
                "result": outcome,
                "result_source": source,
                "recorded": result is not None,
                "result_at": result_at if result is not None else None,
                "background": False,
                "tail": tail,
                "seq": self.shell_seq,
                "worker": worker,
                "subject": tool_entries.CI_SUBJECT if ci else tool_entries.COMMAND_SUBJECT,
                "ci_poll": poll,
                # Output belongs to the whole call. Another segment or substitution can print a URL.
                "created_artifact": outcome == "passed"
                and len(call.parts) == 1
                and not call.parts[index].has_substitution
                and shell_calls._created_artifact(  # noqa: SLF001
                    words,
                    text,
                    self.ci_binding,
                    call.directories[index] if call.placed[index] else "",
                ),
                # An unplaced directory binds nothing: a `cd` the shell decides could be anywhere.
                "cwd": call.poll_directory(index),
                # Titles omit redirects. Keep the distinction without publishing a target.
                "output_redirected": redirected,
                # The displayed title flattens newlines. A comment could then hide a write.
                "multiline_sed_write": command_reads.lookup_words(words)[0] == "sed"
                and any(
                    re.search(r"\n[ \t]*(?:(?:[0-9]+|\$)[ \t]*)?[wW][ \t]+\S", word)
                    for word in words[1:]
                ),
                "cannot_fail": masked,
                "changes_later_in_call": any(
                    i > index
                    for i in (
                        *call.fixers,
                        *call.changing_others,
                        *call.declared_checks,
                        *call.substituted,
                        *(j for j, _target, _at in call.redirect_writes),
                    )
                ),
                "later_redirect": any(j > index for j, _target, _at in call.redirect_writes),
                "fixes": any(i >= index for i in call.fixers)
                or any(j > index for j, _target, _at in call.redirect_writes),
            }
            self._entry_cache.pop(f"command:{identity}", None)
            self._note_artifact(run, call.parts[index], text, len(call.parts) == 1)
            self.commands.setdefault(identity, []).append(run)
            # A call that adds anything beside one check is not a head a checkpoint may drop.
            self._last_added_runs.append((f"command:{identity}", run))

    def _note_artifact(self, run: dict[str, Any], part: _Part, text: str, alone: bool) -> None:
        if run["created_artifact"]:
            run["artifact_key"] = shell_calls._created_key(part.words, text)  # noqa: SLF001
        elif (
            run["result"] == "passed" and not part.has_substitution and run["result_at"] is not None
        ):
            launched = command_reads.strip_wrappers(part.words, listed=True)
            if not launched.words or os.path.basename(launched.words[0]) != "gh":
                return
            args, repo = shell_calls._close_arguments(launched.words[1:])  # noqa: SLF001
            if not repo and not (args and args[-1].lower().startswith("https://github.com/")):
                for assignment in (*part.assignments, *launched.assignments):
                    if assignment.startswith("GH_REPO="):
                        repo = assignment.partition("=")[2]
            action = "deleted"
            key = shell_calls._deleted_key(args, repo, launched.words, self.ci_binding, run["cwd"])  # noqa: SLF001
            if not key:
                key = shell_calls._closed_key(  # noqa: SLF001
                    args, repo, self.ci_binding, run["cwd"], text if alone else ""
                )
                action = "closed"
            if key and run["result_at"] >= run["at"] > self._reversals.get(key, (0.0, ""))[0]:
                self._reversals[key] = (run["at"], action)

    def _reversal(self, key: str, created_at: float) -> dict[str, str]:
        at, action = self._reversals.get(key, (0.0, ""))
        return {"creation_reversal": action} if at > created_at else {}

    def _command_entry(self, history: list[dict[str, Any]]) -> dict[str, Any]:
        index = self._latest(history)
        latest = history[index]
        ci = latest["subject"] == tool_entries.CI_SUBJECT
        source = self._run_source(latest)
        entry: dict[str, Any] = {
            "kind": "command_run",
            "subject": latest["subject"],
            "tier": 2 if ci else 3,
            "at": latest["at"],
            "record_id": latest["record_id"],
            "title": latest["title"],
            "result": latest["result"],
            "earlier_failed": any(
                run["result"] == "failed" for i, run in enumerate(history) if i != index
            ),
            "before_last_change": bool(latest["fixes"]) or self._changed_since(latest),
            **({"written_after": True} if self._written_after(latest) else {}),
            "changed_after": self._changed_after(latest),
            "read_incomplete": self._read_incomplete(latest),
            "source": source,
            "rank": _RESULT_ORDER[latest["result"]]
            if ci
            else (_COMMAND_FAILED_RANK if latest["result"] == "failed" else _COMMAND_RANK),
        }
        entry["cannot_fail"] = bool(latest["cannot_fail"])
        if latest.get("multiline_sed_write"):
            entry["multiline_sed_write"] = True
        if latest.get("output_redirected"):
            entry["output_redirected"] = True
        if latest.get("created_artifact"):
            entry["created_artifact"] = True
            entry.update(
                self._reversal(latest["artifact_key"], latest["result_at"] or latest["at"])
            )
        unrecorded = tool_entries._earlier_unrecorded_ats(history, index)  # noqa: SLF001
        if unrecorded:
            entry["earlier_unrecorded_ats"] = unrecorded
        if latest.get("title_n"):
            entry[record_text.ID_TITLE_FIELD] = f"{latest['title']}\x1e{latest['title_n']}"
        if latest["result_source"]:
            entry["result_source"] = latest["result_source"]
        if latest["result_at"] is not None:
            entry["result_at"] = latest["result_at"]
        if latest["worker"]:
            entry["worker_kind"] = latest["worker"]
        return entry

    def _run_source(self, latest: dict[str, Any]) -> str:
        """Where a run's entry came from, in the harness's own words. The page renders no word for
        `worker_kind`, so the source line names the subagent (owner, 2026-09-28)."""
        edges = self.edges
        who = f"{edges.who} subagent" if latest["worker"] else edges.who
        if latest["background"]:
            return f"{who} {edges.shell} run in the background, no result recorded"
        if not latest["recorded"]:
            return f"{who} {edges.shell}, no result recorded yet"
        # Codex writes a command's record only once it has ended, with its exit status in it.
        return f"{who} {edges.shell} and " + (
            "paired result" if edges is _CLAUDE_EDGES else "its exit status"
        )

    @staticmethod
    def _latest(history: list[dict[str, Any]]) -> int:
        """The index of the run whose evidence is newest: its result's time, or
        its call's with none, and call order between equals (DRC-4702)."""
        return max(
            range(len(history)),
            key=lambda i: (check_results._evidence_at(history[i]), i),  # noqa: SLF001
        )

    def _latest_index(self, key: str, history: list[dict[str, Any]]) -> int:
        """`_latest` of the history `key` names, extended over the runs appended since last asked.

        A history only grows between listings (`_forget_check` drops one whole), so the latest of
        its first n runs stays the latest of those n, and a later run replaces it when its evidence
        is at least as new: `_latest` breaks ties toward the later run. Found afresh, every history
        was read four times per listing, at every step of the live replay.
        """
        count, best = self._latest_at.get(key, (0, 0))
        if count > len(history):
            count, best = 0, 0
        if count == len(history):
            return best
        newest = check_results._evidence_at(history[best]) if count else float("-inf")  # noqa: SLF001
        for i in range(count, len(history)):
            at = check_results._evidence_at(history[i])  # noqa: SLF001
            if at >= newest:
                best, newest = i, at
        self._latest_at[key] = (len(history), best)
        return best

    def _check_entry(
        self, history: list[dict[str, Any]], own: list[dict[str, Any]] | None = None
    ) -> dict[str, Any]:
        index = self._latest(history)
        latest = history[index]
        source = self._run_source(latest)
        entry: dict[str, Any] = {
            "kind": "check_run",
            "subject": "check",
            "at": latest["at"],
            "record_id": latest["record_id"],
            "title": latest["title"],
            "result": latest["result"],
            "earlier_failed": any(
                run["result"] == "failed" for i, run in enumerate(history) if i != index
            ),
            # Another call's write or fixer dated at or after this run (DRC-4709). `_changed_since`
            # answers it from the newest two calls that changed files; every write was read per
            # entry per listing before, which the live replay paid at every step (DRC-5062).
            "before_last_change": bool(latest["fixes"]) or self._changed_since(latest),
            **({"written_after": True} if self._written_after(latest) else {}),
            # Whether a command that may change files followed this run, in its
            # own call or a later one, in command order: the press's
            # `changed_after`, published so the live level can block on it
            # (DRC-4692). Timestamps cannot order two segments of one call.
            "changed_after": self._changed_after(latest),
            "read_incomplete": self._read_incomplete(latest),
            "source": source,
            "rank": _RESULT_ORDER[latest["result"]],
        }
        unrecorded = tool_entries._earlier_unrecorded_ats(history, index)  # noqa: SLF001
        if unrecorded:
            entry["earlier_unrecorded_ats"] = unrecorded
        if latest["result"] == "not-recorded" and entry["earlier_failed"]:
            # Its only recorded result is a failure: ranked with the failures,
            # or twelve writes would push the failure out of the listing.
            entry["rank"] = _RESULT_ORDER["failed"]
        if latest.get("title_n"):
            entry[record_text.ID_TITLE_FIELD] = f"{latest['title']}\x1e{latest['title_n']}"
        if latest["result_source"]:
            entry["result_source"] = latest["result_source"]
        if latest["result_reason"]:
            entry["result_reason"] = latest["result_reason"]
        if latest["result_at"] is not None:
            entry["result_at"] = latest["result_at"]
        if latest["worker"]:
            entry["worker_kind"] = latest["worker"]
        if latest.get("listed"):
            entry["listed_by_reader"] = True
        # Every run's time and whether its own pipeline piped, oldest first and newest kept: a line
        # about how the check ran is judged from these, not from the latest run alone (owner,
        # 2026-10-30,
        # [DEC-29](docs/design-reading-a-session.md#amended-2026-10-30-owner-a-line-about-how-a-check-ran-is-judged-from-the-records-facts-about-that-run)).  # noqa: E501
        # The check's own runs only: a covered failure joins this history for its result, and its
        # runs are another check's (review, 2026-10-30).
        mine = own if own is not None else history
        runs = sorted(mine, key=lambda run: (run.get("at") or 0.0, run.get("seq", 0)))[
            -tool_entries.MAX_PUBLISHED_RUNS :
        ]
        entry["runs"] = [{"at": run["at"], "piped": run.get("piped") is True} for run in runs]
        return entry

    def _forget_check(self, identity: str) -> None:
        """Remove one check's whole history, and every entry and index kept from it."""
        self._first_source.pop(f"check:{identity}", None)
        del self.runs[identity]
        self._latest_at.pop(identity, None)
        for key, sources in list(self._entry_sources.items()):
            if any(source == identity for source, _count in sources):
                self._entry_cache.pop(key, None)
                del self._entry_sources[key]
        self._entry_cache.pop(identity, None)

    def _histories(self) -> list[tuple[str, list[dict[str, Any]], tuple[str, ...]]]:
        """Each listed check's history, a covered failure's runs joined to the pass that covers it,
        and the identities whose runs it holds, its own first."""
        histories = {
            identity: history
            for identity, history in self.runs.items()
            if not all(run["background"] for run in history)
        }
        sources: dict[str, tuple[str, ...]] = {identity: (identity,) for identity in histories}
        latest = {
            identity: history[self._latest_index(identity, history)]
            for identity, history in histories.items()
        }
        passes = [(identity, run) for identity, run in latest.items() if run["result"] == "passed"]
        for identity, run in latest.items():
            if run["result"] != "failed":
                continue
            covering = [
                (key, passed)
                for key, passed in passes
                if check_results._covers_check(passed, run)  # noqa: SLF001
            ]
            if covering:
                key, _passed = max(covering, key=lambda pair: check_results._evidence_at(pair[1]))  # noqa: SLF001
                # Copied on its first join only: `runs` itself is never extended.
                if len(sources[key]) == 1:
                    histories[key] = list(histories[key])
                histories[key].extend(histories.pop(identity))
                sources[key] += sources.pop(identity)
        return [(identity, history, sources[identity]) for identity, history in histories.items()]

    def _last_pass_at(self) -> float | None:
        """The call time of the newest foreground check or tier 3 command whose latest run
        passed."""
        latest = [
            *(history[self._latest_index(key, history)] for key, history in self.runs.items()),
            *(
                history[self._latest_index(f"command:{key}", history)]
                for key, history in self.commands.items()
            ),
        ]
        times = [
            run["at"]
            for run in latest
            if run["result"] == "passed"
            and not run["background"]
            and run.get("subject") != tool_entries.CI_SUBJECT
        ]
        return max(times) if times else None

    def report_scan(self) -> dict[str, Any]:
        # A failed open can also lose the mtime, leaving no reads_from horizon.
        return {**self.scan, "parent_failed": True} if self.parent_failed else self.scan

    def entries(
        self,
        sid: str,
        index: Any = None,
        cap: int = tool_entries.TOOL_REPORT_MAX_ENTRIES,
        *,
        require_complete: bool = False,
    ) -> list[dict[str, Any]]:
        # Without a message index no position is published, and the live replay lists at every
        # step of its window, so the positions are not counted for it.
        listing = self.listing(cap, positions=index is not None, require_complete=require_complete)
        return tool_entries._assemble_entries(self.edges.harness, sid, index, listing)  # noqa: SLF001

    def listing(
        self,
        cap: int = tool_entries.TOOL_REPORT_MAX_ENTRIES,
        *,
        positions: bool = True,
        require_complete: bool = False,
    ) -> _Listing:
        """The listed rows and, unless `positions` is off, the fixed positions, once per tally: it
        adds to `scan`. Complete mode refuses before ranked display truncation."""
        if require_complete and (type(cap) is not int or cap < 0):
            raise ValueError("invalid complete listing allowance")
        histories = self._histories()
        candidates = self._ranked(histories)
        if require_complete and len(candidates) > cap:
            raise tool_entries.ToolReportLimitError(len(candidates), cap)
        self._count_results(candidates)
        listed = candidates[:cap]
        # A created pull request is what a goal such as "create a PR" rests on, and the verdict
        # check reads the listing, so newer checks may not evict it: the newest of those the cap
        # dropped are listed beside it, up to the cap again (owner review, 2026-10-23).
        kept = [row for row in candidates[cap:] if row["subject"] == "pr"]
        listed += kept[:cap]
        self.scan.update(
            background_checks=self._background_tests
            + sum(self._poll_bound(poll, cwd) for poll, cwd in self._background_polls),
            distinct_checks=len(histories),
            commands=len(self.commands),
            written_paths=len(self.writes),
            pull_requests=len(self.prs),
            skills_used=len(self.skills),
            **({"helpers_finished": len(self.helpers)} if self.helpers else {}),
            listed=len(listed),
            more=sum(row["subject"] != "launch" and row not in listed for row in candidates[cap:]),
            background_unpaired=sum(
                row["count"] for row in self.launches.values() if row["completed_at"] is None
            ),
            background_more=sum(row["subject"] == "launch" for row in candidates[cap:]),
        )
        # A fixed position for every check, file and launch the transcript holds, counted whether
        # or not the listing keeps it: evicting one leaves a gap and moves no number after it. A
        # failed check a later pass covers, and one that has only run in the background, leave the
        # candidates but keep their place, or the entries after them would move when it happened.
        if not positions:
            return _Listing(listed, {})
        times = {
            row["_key"]: row["_first_at"]
            for row in candidates
            if row["subject"] not in (tool_entries.COMMAND_SUBJECT, tool_entries.CI_SUBJECT)
        }
        for identity, runs in self.runs.items():
            times.setdefault(f"check:{identity}", min(run["at"] for run in runs))
        return self._positions(listed, times)

    def _positions(self, listed: list[dict[str, Any]], times: dict[str, float]) -> _Listing:
        # The ranked listing can move a rewritten file. First appearance
        # orders ties within a transcript. Separate streams share no order,
        # so reserve their places but publish no ambiguous citation.
        counted = {}
        streams: dict[float, set[str]] = {}
        for key, (stream, _) in sorted(self._first_source.items(), key=lambda item: item[1]):
            if key in times:
                at = times[key]
                counted[key] = at
                streams.setdefault(at, set()).add(stream)
        ambiguous = frozenset(key for key, at in counted.items() if len(streams[at]) > 1)
        counted.update(times)
        return _Listing(listed, counted, ambiguous)

    def _write_entry(self, path: str, write: dict[str, Any]) -> dict[str, Any]:
        who = self.edges.who
        return {
            "kind": "path_written",
            "subject": "write",
            "at": write["at"],
            "record_id": write["record_id"],
            "title": redaction_rows.safe_text(path, tool_entries.TOOL_REPORT_PATH_CHARS),
            "source": f"{who} {'subagent ' if write['worker'] else ''}{write['tool']} call",
            "rank": _WRITE_RANK,
            "_key": f"write:{path}",
            "_first_at": write["first_at"],
            **({"worker_kind": write["worker"]} if write["worker"] else {}),
        }

    def _pr_entry(self, key: str, pr: dict[str, Any]) -> dict[str, Any]:
        who = "Claude subagent" if pr["worker"] else "Claude"
        return {
            "kind": "pr_created",
            **self._reversal(
                shell_calls._artifact_key("pr", pr["repository"], str(pr["number"])),  # noqa: SLF001
                pr["at"],
            ),
            "subject": "pr",
            "at": pr["at"],
            "record_id": pr["record_id"],
            "title": pr["title"],
            "pr_repository": pr["repository"],
            "pr_number": pr["number"],
            "pr_url": pr["url"],
            "source": f"{who} Bash call result's structured pull request record",
            "rank": _PR_RANK,
            "_key": f"pr:{key}",
            "_first_at": pr["at"],
            **({"worker_kind": pr["worker"]} if pr["worker"] else {}),
        }

    @staticmethod
    def _skill_entry(name: str, skill: dict[str, Any]) -> dict[str, Any]:
        who = "Claude subagent" if skill["worker"] else "Claude"
        return {
            "kind": "skill_used",
            "subject": "skill",
            "at": skill["at"],
            "record_id": skill["record_id"],
            "title": skill["title"],
            "source": f"{who} Skill call",
            "rank": _SKILL_RANK,
            "_key": f"skill:{name}",
            "_first_at": skill["at"],
            **({"worker_kind": skill["worker"]} if skill["worker"] else {}),
        }

    def _count_results(self, candidates: list[dict[str, Any]]) -> None:
        last_pass_at = self._last_pass_at()
        work_commands = work_results = 0
        for entry in candidates:
            if entry["subject"] == "check":
                self.scan[str(entry["result"]).replace("-", "_")] += 1
            elif entry["subject"] in (tool_entries.COMMAND_SUBJECT, tool_entries.CI_SUBJECT):
                # Kept apart from the check counters: the page's "N checks" and the live floor's
                # check blockers read those, and a command is not one.
                if entry.get("result_reason") == tool_entries.CI_POLL_UNBOUND:
                    # Counted nowhere: a poll of a pull request this session never touched
                    # is neither a failure that blocks the floor nor a pass that clears it.
                    continue
                # A later pass can lift a blocker without erasing the earlier command's result.
                if entry["subject"] == tool_entries.COMMAND_SUBJECT:
                    work_commands += 1
                    work_results += entry["result"] in ("passed", "failed")
                prefix = "ci" if entry["subject"] == tool_entries.CI_SUBJECT else "command"
                if (
                    entry["subject"] == tool_entries.COMMAND_SUBJECT
                    and entry["result"] == "failed"
                    and last_pass_at is not None
                    and last_pass_at > entry["at"]
                ):
                    # A tier 3 failure blocks the live floor only while nothing later passed:
                    # commands supersede one another by identical text alone, so a retried
                    # command with another flag would otherwise pin the level for the session.
                    # The fact stays listed and can still support a departure.
                    continue
                self.scan[f"{prefix}_{str(entry['result']).replace('-', '_')}"] += 1
        self.scan.update(work_commands=work_commands, work_results=work_results)

    def _ranked(
        self, histories: list[tuple[str, list[dict[str, Any]], tuple[str, ...]]]
    ) -> list[dict[str, Any]]:
        """Every check's entry and every written path, in the order item 4 keeps them."""
        candidates: list[dict[str, Any]] = []
        for identity, history, joined in histories:
            # What the entry is built from: its own runs and every covered failure's, in the order
            # they were joined. A history only grows, so equal lengths are equal runs, and a check
            # that covers or releases a failure changes the sources of both entries it moves.
            sources = tuple((key, len(self.runs[key])) for key in joined)
            entry = self._entry_cache.get(identity)
            if entry is None or self._entry_sources.get(identity) != sources:
                entry = self._check_entry(history, self.runs[identity])
                self._entry_cache[identity] = entry
                self._entry_sources[identity] = sources
            # Its own first run, not the merged history's: a failed run another pass covers joins
            # that pass's history, and the covered run's earlier time must not move the pass's
            # position.
            candidates.append(
                {
                    **entry,
                    "_key": f"check:{identity}",
                    "_first_at": min(run["at"] for run in self.runs[identity]),
                }
            )
        for identity, history in self.commands.items():
            key = f"command:{identity}"
            entry = self._entry_cache.get(key)
            if entry is None:
                entry = self._command_entry(history)
                self._entry_cache[key] = entry
            # Not counted by `entries` for a fixed place: a command listed there would move the
            # number of every check and file after it in a session already read.
            candidates.append(
                {
                    **self._bound(entry, history[self._latest_index(key, history)]),
                    "_key": key,
                    "_first_at": history[0]["at"],
                }
            )
        candidates.extend(self._write_entry(path, write) for path, write in self.writes.items())
        candidates.extend(self._pr_entry(key, pr) for key, pr in self.prs.items())
        candidates.extend(dict(run) for run in self.helpers)
        candidates.extend(self._skill_entry(name, skill) for name, skill in self.skills.items())
        candidates.extend(
            {**launch, "rank": 4, "_key": f"launch:{call_id}", "_first_at": launch["at"]}
            for call_id, launch in self.launches.items()
        )
        # Item 4, amended 2026-10-04: failed, then passed, then written paths,
        # then no recorded result, newest first within each. The page shows the
        # kept ones in time order (orchestrator, 2026-09-24).
        candidates.sort(
            key=lambda row: (
                row["rank"],
                row["subject"] == "launch",
                -float(row["result_at"] if row["subject"] == "helper" else row["at"]),
            )
        )
        return candidates

    def _bound(self, entry: dict[str, Any], latest: dict[str, Any]) -> dict[str, Any]:
        """A CI poll that reads nothing of this session, put down as the plain command it is.

        It keeps its exit status and loses its tier: `cannot_fail` withdraws it from every
        verdict and level, so a pass or a failure of another pull request's checks is neither.
        Decided here and not when the run is read, because a pull request the session created
        or pushed may be recorded after the poll, and the entry cache never sees that arrive.
        """
        if entry["subject"] != tool_entries.CI_SUBJECT or not self._poll_unbound(latest):
            return entry
        return {
            **entry,
            "subject": tool_entries.COMMAND_SUBJECT,
            "tier": 3,
            "cannot_fail": True,
            "result_reason": tool_entries.CI_POLL_UNBOUND,
            "rank": _COMMAND_FAILED_RANK if entry["result"] == "failed" else _COMMAND_RANK,
        }

    def _poll_unbound(self, run: dict[str, Any]) -> bool:
        """Whether a recorded run is a CI poll this session is not bound to.

        The one decision behind the published entry and behind which output tails are tier 3, so
        the press withholds what the fact declares a plain command.
        """
        poll = run.get("ci_poll")
        if poll is None or run["subject"] != tool_entries.CI_SUBJECT:
            return False
        return not self._poll_bound(poll, run["cwd"])

    def _poll_bound(self, poll: ci_read.Poll, cwd: str) -> bool:
        binding = self.ci_binding
        created = [(pr["repository"], pr["number"]) for pr in self.prs.values()]
        return binding is not None and binding.bound(poll, cwd, self.session_dir, created)

    def passes_and_writes(self) -> tuple[tuple[str, str, float], ...]:
        """(record id, title, time) of every latest passing check and written path.

        For the press alone, like the tails. The reading compares (record id,
        title) with the facts its prompt carried: one call can hold several
        checks and writes under one record id, so the id alone would read a
        sibling as carried. A pass the listing's cap left
        out, or one that arrived after the facts were published, is part of
        the record it did not read, and "not shown by the record" cannot stand
        on it. A check's time is its result's where one arrived. The ruling:
        [DEC-17](docs/design-reading-a-session.md#amended-2026-10-04-owner-what-the-agent-claims-is-its-own-constraint)
        """
        return tuple(
            sorted(
                (
                    str(row["record_id"]),
                    str(row["title"]),
                    float(row.get("result_at") or row["at"]),
                )
                for row in self._ranked(self._histories())
                if row["subject"] == "write" or row.get("result") == "passed"
            )
        )

    def tails(self) -> dict[str, str]:
        """Each check's latest foreground run's redacted output tail, by call id."""
        latest = (history[self._latest(history)] for history in self.runs.values())
        tails = {
            run["record_id"]: run["tail"] for run in latest if not run["background"] and run["tail"]
        }
        # A command's tail is the call's output, so it is keyed by the call as a check's is. It
        # never overrides a check's own, and `tier3_calls` says which calls a different vendor
        # may not be sent.
        for history in self.commands.values():
            run = history[self._latest(history)]
            if run["tail"]:
                tails.setdefault(run["record_id"], run["tail"])
        return tails

    def quotable(self) -> dict[tuple[str, str], str]:
        """(call id, check line) to the redacted output tail the call's rules attribute to that
        one check, for the press and the unasked lane.

        The text a harness verdict's reason quotes is looked for here and nowhere else: the
        evaluator read the whole transcript, so its quote is in some tool output by construction,
        and only output a recorded check owns can show anything. A foreground latest run whose
        call ran that one check and nothing else that may print, with no later command that may
        have changed files. A later Write or Edit tool call is not excluded here: the check
        fact's own stale mark is, and the verdict test reads it. An echo, a read, a second
        check in the call and a tier 3 command are never here. Never published, stored or sent.
        """
        found: dict[tuple[str, str], str] = {}
        for history in self.runs.values():
            run = history[self._latest(history)]
            if (
                run["tail"]
                and run["tail"] != check_results.TAIL_WITHHELD
                and run.get("attributable") is True
                and run["recorded"]
                and not run["background"]
                and not self._changed_after(run)
            ):
                found[(run["record_id"], run["title"])] = run["tail"]
        return found

    def all_masked(self) -> value_scrub.MaskedValues:
        return value_scrub.MaskedValues(
            self.masked_values, self.masked_added, self.masked_late, self.masked_nested
        )

    def tier3_calls(self) -> frozenset[str]:
        """The call ids that ever held a listed foreground run of a tier 3 command, not only the
        latest: a command that re-ran in a later call leaves the earlier call's output tail behind,
        and that tail is not a tier 1 or 2 tail either
        ([DEC-31](docs/design-reading-a-session.md#dec-31-the-text-of-a-command-that-is-not-a-check-may-leave-the-machine-by-vendor))."""
        return frozenset(
            run["record_id"]
            for history in self.commands.values()
            for run in history
            if run["subject"] == tool_entries.COMMAND_SUBJECT or self._poll_unbound(run)
        )

    def passing_calls(self) -> frozenset[str]:
        """The call ids that ever held a run that passed, not only the latest run of its check.

        Every run is read, as `tier3_calls` reads every run: a check that failed in a later call
        leaves the earlier call's passing output behind in that call's tail.
        """
        return frozenset(
            run["record_id"]
            for history in self._all_histories()
            for run in history
            if run["result"] == "passed"
        )

    def shared_calls(self) -> frozenset[str]:
        """The call ids whose output tail is not one check's own.

        A call's tail is the whole call's output. It is shared when a run in it is not attributed
        to that one check (a chained or piped call, where a passing run's output sits beside a
        failure's), or when more than one run was recorded for the call, check or command. A
        passing run in such a call is not always recorded as `passed`, because the call's one
        exit status settles none of its runs, so `passing_calls` alone misses the common
        `ruff check . && pytest` that failed.
        """
        seen: dict[str, int] = {}
        shared: set[str] = set()
        for history in self._all_histories():
            for run in history:
                call = run["record_id"]
                seen[call] = seen.get(call, 0) + 1
                if run.get("attributable", True) is not True:
                    shared.add(call)
        shared.update(call for call, count in seen.items() if count > 1)
        return frozenset(shared)

    def _all_histories(self) -> Iterable[list[dict[str, Any]]]:
        return (*self.runs.values(), *self.commands.values())

    def _written_after(self, run: dict[str, Any]) -> bool:
        return bool(run.get("later_redirect")) or any(
            end >= run["at"] and cid != run["record_id"] for end, cid in self._recorded_writes
        )

    def _changed_after(self, run: dict[str, Any]) -> bool:
        # `changing_seqs` only ever grows, so the newest decides: with a command per entry the scan
        # of every changing command made the listing quadratic in a session's commands.
        return (
            bool(run["changes_later_in_call"])
            or (bool(self.changing_seqs) and self.changing_seqs[-1] > run["seq"])
            or (self.edges is _CODEX_EDGES and self._changed_since(run))
        )

    def _changed_since(self, run: dict[str, Any]) -> bool:
        """Whether another call's change is dated at or after the run's start (`_changed_at`).

        Order by start cannot place a change that overlapped the run. Only the newest change of two
        calls is kept, which is all one run's exclusion of its own call needs, so the press stays
        linear in a session's commands.
        """
        count, newest = self._newest_writes
        if count != len(self.write_calls):
            ends: dict[str, float] = {}
            for at, call_id in self.write_calls:
                ends[call_id] = max(at, ends.get(call_id, at))
            newest = tuple(sorted(((at, cid) for cid, at in ends.items()), reverse=True)[:2])
            self._newest_writes = (len(self.write_calls), newest)
        return next(
            (at >= run["at"] for at, call_id in newest if call_id != run["record_id"]), False
        )

    def _read_incomplete(self, run: dict[str, Any]) -> bool:
        return run["result"] == "passed" and (
            self.named_unread
            or self.parent_failed
            or self.orphan_unread
            or (self.reads_from is not None and run["at"] < self.reads_from)
        )

    def read_incomplete(self) -> frozenset[tuple[str, str]]:
        """Latest passes the bounded scan or missing named child cannot vouch for."""
        latest = (history[self._latest(history)] for history in self._all_histories())
        return frozenset(
            (run["record_id"], run["title"]) for run in latest if self._read_incomplete(run)
        )

    def changed_after(self) -> frozenset[tuple[str, str]]:
        """(call id, check line) for each latest run a later command may have changed.

        In command order: a changing segment after the check in its own call,
        or any later call that ran and may change files. A change before the
        check, or a read-only command after it, does not count.
        """
        latest = (history[self._latest(history)] for history in self._all_histories())
        return frozenset(
            (run["record_id"], run["title"]) for run in latest if self._changed_after(run)
        )


def _press(tally: _ToolReportTally) -> tool_entries.PressChecks:
    return tool_entries.PressChecks(
        tally.tails(),
        tally.changed_after(),
        tally.read_incomplete(),
        tally.passes_and_writes(),
        tally.removals(),
        tally.all_masked(),
        tally.masked_values_partial,
        tally.tier3_calls(),
        tally.quotable(),
        tally.passing_calls(),
        tally.shared_calls(),
    )


class _LaunchTally(_ToolReportTally):
    """The background launches alone, by the same rule as the whole record.

    Its runs, writes, commands and their counts stay empty because nothing looked, never because
    there were none: read only the launches from it. The board needs just those for every session it
    shows, and building the whole record for them was over nine tenths of its first reading
    (265 s for 149 sessions, measured 2026-12-30).
    """

    def add(
        self,
        at: float,
        cwd: str,
        call_id: str,
        name: str,
        tool_input: dict[str, Any],
        worker: str = "",
    ) -> None:
        if name in {"Bash", "Agent", "Task", "Monitor"}:
            super().add(at, cwd, call_id, name, tool_input, worker)

    def _add_pull_request(self, at: float, call_id: str, worker: str) -> None:
        pass

    def _add_shell(
        self,
        at: float,
        cwd: str,  # noqa: ARG002 - the whole record's signature
        call_id: str,
        tool_input: dict[str, Any],
        worker: str,
        stream: str,
    ) -> None:
        answer = self._launch_result(call_id, stream)
        moved = self.edges.launches and bool(_MOVED_TO_BACKGROUND_RE.match(answer[1]))
        call = shell_calls._ShellLaunch(tool_input, moved=moved)  # noqa: SLF001
        self._add_shell_launch(call, at, call_id, tool_input, worker, stream, answer)
