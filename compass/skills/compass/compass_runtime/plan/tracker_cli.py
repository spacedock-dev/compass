"""Run only the CLI commands assembled by a registered Plan adapter."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from compass_runtime import ci_read, git_status, io, supervise

from .tracker_source import is_linear_id

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from .tracker_source import Declaration

GITHUB_API = "https://api.github.com"
GITHUB_GRAPHQL = f"{GITHUB_API}/graphql"
LINEAR_VIEWER_QUERY = "query { viewer { id } }"
LINEAR_MILESTONE_LIMIT = 50
LINEAR_MILESTONE_QUERY = f"""
query ProjectMilestones($id: String!) {{
  project(id: $id) {{
    id
    projectMilestones(first: {LINEAR_MILESTONE_LIMIT}) {{
      nodes {{ id project {{ id }} description }}
      pageInfo {{ hasNextPage }}
    }}
  }}
}}
"""
ISSUE_TEXT_BATCH_SIZE = 20
LINEAR_ISSUE_TEXT_QUERY = f"""
query IssueText($ids: [ID!]!) {{
  issues(filter: {{id: {{in: $ids}}}}, first: {ISSUE_TEXT_BATCH_SIZE}) {{
    nodes {{ id updatedAt description }}
    pageInfo {{ hasNextPage }}
  }}
}}
"""
_LINEAR_READ_COMMANDS = frozenset({("project", "view"), ("milestone", "list"), ("issue", "query")})
# Leave time to clean up an optional read timeout and publish the completed membership.
_OPTIONAL_RESERVE_SECONDS = 0.25

STDOUT_LIMIT = 256 * 1024
STDERR_LIMIT = 8 * 1024
REFRESH_BYTES = 1024 * 1024
REFRESH_CALLS = 32

_ENV_OVERRIDES = frozenset(
    {"GITHUB_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "GIT_DIR", "GIT_WORK_TREE", "DEBUG"}
)
_CLI_OVERRIDES = ("GH_", "GITLAB_", "GL_", "GLAB_", "OAUTH_TOKEN", "REMOTE_ALIAS", "LINEAR_")


class Reason(StrEnum):
    DISABLED = "disabled"
    REFRESHING = "refreshing"
    CLI_MISSING = "cli-missing"
    SIGNED_OUT = "signed-out"
    RATE_LIMITED = "rate-limited"
    TIMEOUT = "timeout"
    NOT_FOUND = "not-found-or-inaccessible"
    PARTIAL = "partial-result"
    UNREADABLE_OUTPUT = "unreadable-output"
    LIMIT_EXCEEDED = "limit-exceeded"
    CLI_FAILED = "cli-failed"
    MISSING_TEAM_SCOPE = "missing-team-scope"
    UNKNOWN_WORKSPACE = "unknown-workspace"


class TrackerError(Exception):
    def __init__(self, reason: Reason) -> None:
        super().__init__(reason.value)
        self.reason = reason


def _check_linear_result(code: int, stdout: bytes, stderr: bytes) -> None:
    error = stderr.lower()
    if code == 4:
        reason = (
            Reason.UNKNOWN_WORKSPACE if b"not found in credentials" in error else Reason.SIGNED_OUT
        )
        raise TrackerError(reason)
    if code == 3:
        raise TrackerError(Reason.NOT_FOUND)
    if code == 1 and b"no default team configured" in error:
        raise TrackerError(Reason.MISSING_TEAM_SCOPE)
    if b"partial data" in error or (code != 0 and stdout.strip()) or (code == 0 and stderr.strip()):
        # An array accompanied by a CLI failure or warning cannot prove full membership.
        raise TrackerError(Reason.PARTIAL)


def environment(environ: Mapping[str, str]) -> dict[str, str]:
    # Windows treats environment names case-insensitively, including account and host overrides.
    clean = ci_read.environment(
        {
            key: value
            for key, value in environ.items()
            if key.upper() not in _ENV_OVERRIDES and not key.upper().startswith(_CLI_OVERRIDES)
        }
    )
    clean["GH_TELEMETRY"] = "0"
    return clean


def resolve(source: Declaration, environ: Mapping[str, str]) -> str | None:
    executable = git_status.executable(source.executable, environ)
    if os.name == "nt" and executable is not None and not executable.lower().endswith(".exe"):
        # Windows may interpret a batch file through a shell even with argv and shell=False.
        return None
    return executable


def _exit_reason(stderr: bytes) -> Reason:
    text = stderr.decode("utf-8", "replace")
    if re.search(r"\b429\b|rate limit", text, re.IGNORECASE):
        return Reason.RATE_LIMITED
    if re.search(
        r"\b401\b|gh auth login|not logged in|authentication required|bad credentials",
        text,
        re.IGNORECASE,
    ):
        return Reason.SIGNED_OUT
    if re.search(
        r"\b40[34]\b|not found|could not resolve to|resource not accessible", text, re.IGNORECASE
    ):
        return Reason.NOT_FOUND
    return Reason.CLI_FAILED


def _json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _non_json_constant(_word: str) -> object:
    raise ValueError("non-JSON constant")


def _linear_api_variables(query: str, raw: str) -> bool:
    try:
        variables = json.loads(raw, object_pairs_hook=_json_object)
    except (ValueError, RecursionError):
        return False
    if not isinstance(variables, dict):
        return False
    if query == LINEAR_MILESTONE_QUERY:
        project = variables.get("id")
        return set(variables) == {"id"} and isinstance(project, str) and is_linear_id(project)
    ids = variables.get("ids")
    return (
        set(variables) == {"ids"}
        and isinstance(ids, list)
        and 1 <= len(ids) <= ISSUE_TEXT_BATCH_SIZE
        and all(isinstance(identity, str) and is_linear_id(identity) for identity in ids)
        and len(ids) == len(set(ids))
    )


def _response(code: int, stdout: bytes, stderr: bytes, *, graphql: bool) -> object:
    if code == 4:
        raise TrackerError(Reason.SIGNED_OUT)
    if code != 0 and not graphql:
        raise TrackerError(_exit_reason(stderr))
    try:
        value = json.loads(
            stdout.decode("utf-8"),
            object_pairs_hook=_json_object,
            parse_constant=_non_json_constant,
        )
    except (ValueError, RecursionError):
        raise TrackerError(_exit_reason(stderr) if code else Reason.UNREADABLE_OUTPUT) from None
    # gh prints GraphQL errors to stdout even when it exits nonzero.
    if code != 0:
        errors = value.get("errors") if isinstance(value, dict) else None
        if not isinstance(errors, list) or not errors:
            raise TrackerError(_exit_reason(stderr))
    return value


class TrackerCLI:
    """One source refresh's rooted executable, private launch context and remaining allowance."""

    def __init__(
        self,
        source: Declaration,
        *,
        deadline: float,
        clock: Callable[[], float] = time.monotonic,
        environ: Mapping[str, str] | None = None,
        runner: Callable[..., subprocess.CompletedProcess[Any]] | None = None,
        check_current: Callable[[], None] | None = None,
        on_spawn: Callable[[supervise.Group], None] | None = None,
    ) -> None:
        self._deadline = deadline
        self._clock = clock
        self._runner = runner
        self._check_current = check_current
        self._on_spawn = on_spawn
        self._env = environment(os.environ if environ is None else environ)
        self._linear_workspace = source.workspace if source.provider == "linear" else None
        if self._linear_workspace is not None:
            # The empty override masks the CLI's global config key while allowing stored logins.
            self._env.update(LINEAR_API_KEY="", LINEAR_IGNORE_ENV_FILE="1")
        executable = resolve(source, self._env)
        if executable is None:
            raise TrackerError(Reason.CLI_MISSING)
        self._executable = executable
        self._calls = 0
        self._bytes = 0

    def _remaining(self, deadline: float) -> float:
        if self._check_current is not None:
            self._check_current()
        remaining = deadline - self._clock()
        if remaining <= 0:
            raise TrackerError(Reason.TIMEOUT)
        return remaining

    def _capture(
        self, arguments: tuple[str, ...], deadline: float, *, cleanup_deadline: float | None
    ) -> tuple[int, bytes, bytes]:
        def before_spawn() -> None:
            self._remaining(deadline)

        with (
            tempfile.TemporaryDirectory(prefix="compass-tracker-cwd-") as cwd,
            tempfile.TemporaryDirectory(prefix="compass-tracker-out-") as output_dir,
        ):
            if self._linear_workspace is not None:
                # Stop the CLI finding ancestor configuration when its temp root is in a repo.
                (Path(cwd) / ".linear.toml").touch()
            with (
                tempfile.NamedTemporaryFile(dir=output_dir, delete=False) as stdout,
                tempfile.NamedTemporaryFile(dir=output_dir, delete=False) as stderr,
            ):
                options: dict[str, Any] = {
                    "input": b"",
                    "cwd": cwd,
                    "stdout": stdout,
                    "stderr": stderr,
                    "env": self._env,
                    "timeout": self._remaining(deadline),
                    "deadline": deadline,
                    "cleanup_deadline": cleanup_deadline,
                    "before_spawn": before_spawn,
                    "on_spawn": self._on_spawn,
                    "check": False,
                    "output_limits": ((stdout.name, STDOUT_LIMIT), (stderr.name, STDERR_LIMIT)),
                }
                if self._runner is None:
                    result = supervise.run([self._executable, *arguments], **options)
                else:
                    result = self._runner([self._executable, *arguments], **options)
            self._remaining(deadline)
            out = io.read_prefix_bytes(stdout.name, max_bytes=STDOUT_LIMIT + 1, root=output_dir)
            err = io.read_prefix_bytes(stderr.name, max_bytes=STDERR_LIMIT + 1, root=output_dir)
        return result.returncode, out, err

    def _linear_api_read(self, arguments: tuple[str, ...]) -> bool:
        if self._linear_workspace is None:
            return False
        scope = ("--workspace", self._linear_workspace)
        if arguments == (*scope, "api", LINEAR_VIEWER_QUERY):
            return True
        if (
            len(arguments) == 6
            and arguments[:3] == (*scope, "api")
            and arguments[3] in (LINEAR_ISSUE_TEXT_QUERY, LINEAR_MILESTONE_QUERY)
            and arguments[4] == "--variables-json"
        ):
            if _linear_api_variables(arguments[3], arguments[5]):
                return True
            raise TrackerError(Reason.UNREADABLE_OUTPUT)
        if arguments[:3] != (*scope, "--no-input") or arguments[3:5] not in _LINEAR_READ_COMMANDS:
            raise TrackerError(Reason.UNREADABLE_OUTPUT)
        return False

    def read_json(self, arguments: tuple[str, ...], *, optional: bool = False) -> object:
        """Read a fixed adapter command with validated operands. Any refusal discards its output."""
        api_read = self._linear_api_read(arguments)
        reserve = _OPTIONAL_RESERVE_SECONDS if optional or api_read else 0
        deadline = self._deadline - reserve
        cleanup_deadline = deadline + reserve / 2 if reserve else None
        self._remaining(deadline)
        if self._calls >= REFRESH_CALLS or self._bytes >= REFRESH_BYTES:
            raise TrackerError(Reason.LIMIT_EXCEEDED)
        self._calls += 1
        try:
            code, stdout, stderr = self._capture(
                arguments, deadline, cleanup_deadline=cleanup_deadline
            )
        except subprocess.TimeoutExpired:
            raise TrackerError(Reason.TIMEOUT) from None
        except supervise.OversizedError:
            raise TrackerError(Reason.LIMIT_EXCEEDED) from None
        except (OSError, subprocess.SubprocessError):
            raise TrackerError(Reason.CLI_FAILED) from None
        self._bytes += len(stdout) + len(stderr)
        if len(stdout) > STDOUT_LIMIT or len(stderr) > STDERR_LIMIT or self._bytes > REFRESH_BYTES:
            raise TrackerError(Reason.LIMIT_EXCEEDED)
        if self._linear_workspace is not None:
            _check_linear_result(code, stdout, stderr)
        return _response(code, stdout, stderr, graphql=arguments[:2] == ("api", GITHUB_GRAPHQL))
