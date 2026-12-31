"""One whole Bash call: where each command ran, its checks, and what it created or closed."""

from __future__ import annotations

import hashlib
import json
import os
import re
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from . import (
    check_results,
    ci_read,
    command_reads,
    project_scripts,
    shell_checks,
    shell_lexer,
    value_scrub,
)
from .check_results import (
    _ANSI_RE,
    _LAST_LINE_MAX,
    _LAST_LINE_SUMMARIES,
    _TRAILING_LINES,
    _CallValues,
)
from .redaction import recognition
from .redaction import words as redaction_words
from .shell_checks import _always_zero
from .shell_lexer import _CD_OPTION_RE, _PYTHON_RE

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from . import git_status
    from .config import RuntimeConfig
    from .shell_checks import _Part


_SCRUB_MIN_CHARS = value_scrub.SCRUB_MIN_CHARS


_gh_api_reads_only = command_reads.gh_api_reads_only


def _changed_directory(current: str, known: bool, args: list[str]) -> tuple[str, bool]:
    """Where a `cd` with these arguments leaves the shell, and whether that is
    known as a path. `-L`, `-P`, `-e`, `-@` and `--` are options."""
    while args and _CD_OPTION_RE.match(args[0]):
        args = args[1:]
    if args[:1] == ["--"]:
        args = args[1:]
    if not args or args[0] == "-":
        return current, False
    target = os.path.normpath(os.path.join(current or "/", args[0]))
    if args[0].startswith("-") or not shell_lexer._placeable(args[0]):  # noqa: SLF001
        return target, False
    return target, known or os.path.isabs(args[0])


def _after_loops(loops: list[str], closed: int, current: str, known: bool) -> bool:
    """Whether the directory is still known after `done` closes `closed` loops: a loop that moved
    it may have run once or not at all."""
    for _ in range(min(closed, len(loops))):
        known = known and loops.pop() == current
    return known


def _conditional_directory(
    state: tuple[str, bool, bool], conditions: list[tuple[str, bool, bool]], syntax: tuple[str, ...]
) -> tuple[str, bool, bool]:
    current, known, cdpath = state
    for word in syntax:
        if word in {"if", "case"}:
            conditions.append((current, known, cdpath))
            known = False
        elif word in {"else", "elif", "case-arm"} and conditions:
            current, _known, cdpath = conditions[-1]
            known = False
        elif word in {"fi", "esac"} and conditions:
            conditions.pop()
            known = False
    return current, known, cdpath


def _pipe_filter(part: _Part) -> bool:
    """Only stdin transforms: file operands or an input redirect can print
    an unrelated check summary even though the command is read-only."""
    if any("<" in redirect.kind for redirect in part.redirects) or not part.words:
        return False
    command, *args = part.words
    if command in {"tail", "head"}:
        return (
            re.fullmatch(
                r"(?:(?:-\d+|-[nc](?:\s+)?\d+|--(?:lines|bytes)(?:=|\s+)\d+)\s*)*(?:-)?",
                " ".join(args),
            )
            is not None
        )
    if command != "grep":
        return False
    while args and re.fullmatch(r"-[EFGivwxonqschHab]+|--line-buffered|--color=\w+", args[0]):
        args = args[1:]
    if args[:1] == ["--"]:
        args = args[1:]
    return len(args) == 1 or (len(args) == 2 and args[1] == "-")


def _summary_for(
    call: _ShellCall,
    index: int,
    words: list[str],
    attributable: bool,
    *,
    tail: str,
    trailers: bool = True,
) -> str:
    """The last-line result for one check, where the whole window is not already its own."""
    if attributable or not call.last_line_may_speak(index):
        return ""
    # An earlier check of the same runner prints the same shape of line, and with `&&` the later
    # one may never have run, so the last line cannot be told apart as this check's.
    runner = check_results._summary_runner(words)  # noqa: SLF001
    if any(
        check_results._summary_runner(call.words[c][0]) == runner  # noqa: SLF001
        for c in call.checks
        if c < index
    ):
        return ""
    return check_results._last_line_summary(words, check_results._redacted(tail), trailers=trailers)  # noqa: SLF001


_GH_REPO = r"https://github\.com/[\w.-]+/[\w.-]+/"
_GH_PROJECT = r"https://github\.com/(?:users|orgs)/[\w.-]+/projects/[0-9]+"
_LINEAR = r"https://linear\.app/[\w-]+/"
_CREATION_URLS: dict[tuple[str, ...], str] = {
    ("gh", "issue", "create"): _GH_REPO + r"issues/[0-9]+",
    ("gh", "pr", "create"): _GH_REPO + r"pull/[0-9]+",
    ("gh", "release", "create"): _GH_REPO + r"releases/tag/[\w.%+/-]+",
    ("gh", "project", "create"): _GH_PROJECT,
    ("gh", "project", "item-add"): _GH_PROJECT + r"(?:/views/[0-9]+)?\?(?:[\w=-]+&)*itemId=[0-9]+",
    ("linear", "issue", "create"): _LINEAR + r"issue/[A-Z][A-Z0-9]*-[0-9]+(?:/[\w-]+)?",
    ("linear", "project", "create"): _LINEAR + r"project/[\w-]+",
}


def _creation_url(pattern: str, text: str) -> bool:
    return bool(pattern and re.search(r"(?<!\S)" + pattern + r"(?!\S)", text))


def _creation_target(args: list[str], names: tuple[str, ...]) -> str:
    """One explicit selector, empty for a default and an impossible target for ambiguity."""
    values = []
    for i, word in enumerate(args):
        key, equals, value = word.partition("=")
        if key in names:
            values.append(value if equals else args[i + 1] if i + 1 < len(args) else "")
        elif "-R" in names and word.startswith("-R"):
            values.append(word[2:])
    if not values:
        return ""
    return values[0] if len(values) == 1 and values[0] else "?"


def _creation_operand(args: list[str]) -> str:
    """The release tag or project number, skipping the options that take a value."""
    words = iter(args)
    for word in words:
        if word == "--":
            return next(words, "")
        if word in {
            "-R",
            "--repo",
            "--owner",
            "--url",
            "--format",
            "-F",
            "--notes-file",
            "-n",
            "--notes",
            "--notes-start-tag",
            "--target",
            "-t",
            "--title",
            "--discussion-category",
        }:
            next(words, None)
        elif not word.startswith("-"):
            return word
    return ""


def _project_json_url(text: str) -> str:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError
        return obj

    def invalid_constant(_value: str) -> None:
        raise ValueError

    try:
        obj = json.loads(text, object_pairs_hook=unique, parse_constant=invalid_constant)
    except (ValueError, RecursionError):
        return ""
    url = obj.get("url") if isinstance(obj, dict) else None
    return url if isinstance(url, str) else ""


_JQ_FIELDS = re.compile(r"\{\s*([A-Za-z_]\w*)(?:\s*,\s*([A-Za-z_]\w*))*\s*\}")


def _selects_url(expression: str) -> bool:
    """A jq that only picks gh's own fields, `url` among them, so the URL is still gh's."""
    if not _JQ_FIELDS.fullmatch(expression.strip()):
        return False
    return "url" in {name.strip() for name in expression.strip()[1:-1].split(",")}


def _created_artifact(words: list[str], text: str, binding: _CiBinding | None, cwd: str) -> bool:
    pattern = _CREATION_URLS.get(tuple(words[:3]))
    if not pattern:
        return False
    args = words[3:]
    project = words[:2] == ["gh", "project"]
    # A help example, preview body or user-defined output can supply any URL. For gh project,
    # -t is --template and -q is --jq; elsewhere -t is a title.
    shaping = {"--template", *(("-t",) if project else ())}
    if any(word.partition("=")[0] in {"-h", "--help", "--dry-run", *shaping} for word in args):
        return False
    jq = _creation_target(args, ("--jq", "-q"))
    if jq and not (project and _selects_url(jq)):
        return False
    # gh prints the link on its own line. Linear can precede it with a status.
    line = text.rstrip().rpartition("\n")[2].strip()
    if words[:3] == ["gh", "project", "create"] and _creation_target(args, ("--format",)) == "json":
        line = _project_json_url(text)
    if not _creation_url(pattern, line):
        return False
    if words[0] == "linear":
        workspace = _creation_target(args, ("--workspace", "-w"))
        return (
            not workspace
            or line.partition("https://linear.app/")[2].partition("/")[0].lower()
            == workspace.lower()
        )
    return _github_creation(words, line, binding, cwd)


def _github_creation(words: list[str], line: str, binding: _CiBinding | None, cwd: str) -> bool:
    args = words[3:]
    if any(c.isspace() for c in line):
        return False
    path = line.partition("?")[0].split("/")[3:]
    if words[1] == "project":
        owner = _creation_target(args, ("--owner",))
        if owner not in ("", "@me") and owner.lower() != path[1].lower():
            return False
        return words[2] == "create" or (
            not any(arg.startswith(("-t", "-q")) for arg in args)
            and _creation_operand(args) == path[3]
        )
    if words[1] == "release" and _creation_operand(args) != unquote("/".join(path[4:])):
        return False
    repo = _creation_target(args, ("-R", "--repo"))
    returned = "/".join(path[:2]).lower()
    if repo:
        return ci_read._poll_repository(repo.lower()) == returned  # noqa: SLF001
    host, remote = binding._remote(cwd) if binding and cwd else ("", "")  # noqa: SLF001
    return not remote or (host.lower() == "github.com" and remote.lower() == returned)


def _artifact_key(kind: str, owner: str, target: str) -> str:
    # The URL came from command output. Only this bounded join key stays in the tally.
    return hashlib.sha256(json.dumps([kind, owner.lower(), target]).encode()).hexdigest()


def _created_key(words: list[str], text: str) -> str:
    if words[0] != "gh" or words[2] != "create":
        return ""
    link = text.rstrip().rpartition("\n")[2].strip()
    if words[1] == "project" and _creation_target(words[3:], ("--format",)) == "json":
        link = _project_json_url(text)
    path = link.split("/")[3:]
    if words[1] == "project":
        return _artifact_key("project", path[1], path[3])
    target = unquote("/".join(path[4:])) if words[1] == "release" else path[3]
    return _artifact_key(words[1], "/".join(path[:2]), target)


def _close_arguments(args: list[str]) -> tuple[list[str], str]:
    """Keep flag values out of the positional target."""
    help_requested = False
    duplicate = False
    positional: list[str] = []
    repo = ""
    words = iter(args)
    for arg in words:
        # Only switches can precede another short flag. In -dcRc/d the R is comment
        # text, and for issues -r takes a reason instead of selecting a rebase.
        switches, attached = ("y", "ctbFAr") if positional[:1] == ["issue"] else ("dmsry", "ctbFA")
        word = re.sub(rf"^-[{switches}]+(?=[hRctbFA])", "-", arg)
        option, equals, value = word.partition("=")
        if word == "--":
            positional.extend(words)
            break
        if option == "--help":
            # gh 2.107.0 honors the last --help value but shows help even for -h=false.
            help_requested = value not in ci_read._FALSE  # noqa: SLF001
            continue
        if option == "--dry-run" or word.startswith("-h"):
            return [], ""
        if option == "--repo" or word.startswith("-R"):
            selector = (
                value if equals else word[2:] if option not in {"-R", "--repo"} else next(words, "")
            )
            repo = "?" if repo or not selector else selector
        elif (
            option
            in {
                "-c",
                "--comment",
                "--reason",
                "-t",
                "--subject",
                "-b",
                "--body",
                "-F",
                "--body-file",
                "-A",
                "--author-email",
                "--match-head-commit",
            }
            or (option == "-r" and positional[:1] == ["issue"])
            or option == "--duplicate-of"
        ):
            # The flag can precede the subcommand, so check its scope after collecting the words.
            duplicate = duplicate or option == "--duplicate-of"
            if not equals:
                next(words, None)
        elif not word.startswith("-"):
            positional.append(word)
        elif not re.fullmatch(r"--?[a-z-]+", option) and not re.match(rf"^-[{attached}]", option):
            # An expanded flag name can request help or select another repo.
            # Expansion in an attached value leaves the flag itself known.
            return [], ""
    misplaced = duplicate and positional[:2] != ["issue", "close"]
    return ([], "") if help_requested or misplaced else (positional, repo)


def _closed_key(
    args: list[str], repo: str, binding: _CiBinding | None, cwd: str, output: str
) -> str:
    if len(args) != 3 or args[:2] not in (["pr", "close"], ["issue", "close"], ["pr", "merge"]):
        return ""
    kind, action, target = args
    owner = ci_read._poll_repository(repo.lower()) or repo  # noqa: SLF001
    path = "pull" if kind == "pr" else "issues"
    link = re.fullmatch(
        rf"https://github\.com/([\w.-]+/[\w.-]+)/{path}/([0-9]+)/?", target, re.IGNORECASE
    )
    if link:
        if repo and owner != link[1].lower():
            return ""
        owner, target = link.groups()
    elif not repo and binding and cwd:
        host, remote = binding._remote(cwd)  # noqa: SLF001
        if remote and host.lower() != "github.com":
            return ""
        owner = remote
    # A PR operand can also name a branch. Only normalize issue numbers to the creation URL.
    target = target.removeprefix("#").lstrip("0") if kind == "issue" else target
    if action == "merge":
        # Exit zero can mean queued. Only the command's own confirmation counts.
        merged = re.search(
            r"^(?:✓ )?(?:(?:Squashed|Rebased) and )?Merged"
            r"(?: pull request ([\w.-]+/[\w.-]+)?#([0-9]+)(?: \(.*\))?)?$",
            output.strip(),
            re.IGNORECASE | re.MULTILINE,
        )
        if not merged or (merged[2] and merged[2] != target):
            return ""
        if merged[1]:
            if owner and owner.lower() != merged[1].lower():
                return ""
            owner = merged[1]
    return _artifact_key(kind, owner, target) if owner else ""


def _deleted_key(
    args: list[str], repo: str, words: list[str], binding: _CiBinding | None, cwd: str
) -> str:
    if args[:2] == ["project", "delete"]:
        owner = _creation_target(words[3:], ("--owner",))
        target = _creation_operand(words[3:])
        return _artifact_key("project", owner, target) if owner and target else ""
    if len(args) != 3 or args[:2] not in (["release", "delete"], ["issue", "delete"]):
        return ""
    kind, _, target = args
    owner = ci_read._poll_repository(repo.lower()) or ""  # noqa: SLF001
    if not repo and binding and cwd:
        host, remote = binding._remote(cwd)  # noqa: SLF001
        owner = remote if host.lower() == "github.com" else ""
    return _artifact_key(kind, owner, target) if owner else ""


def _chain_passes(
    call: _ShellCall, text: str, added: Mapping[int, dict[str, Any]], *, trailers: bool = True
) -> None:
    """Pass the checks `&&` joins ahead of a later check that is shown to have run.

    `&&` runs what follows only once what precedes it exits 0, so a check whose output's last line
    is its own runner's summary, passing or failing, proves every check chained ahead of it passed.
    That is the measured shape `ruff check . && ruff format --check . && mypy | tail -3` takes: the
    call's status is `tail`'s, so the earlier checks read "ran, result not recorded" although mypy's
    summary shows each of them exited 0 (2,848 runs on one session, 2026-10-28). The last line is
    the later check's only where `last_line_may_speak` allows it and no earlier check shares its
    runner, `_summary_for`'s two conditions, and never through `rtk`, whose output may be rewritten.
    """
    last = call.checks[-1] if call.checks else None
    if last is None or last not in added:
        return
    words, rtk = call.words[last]
    runner = check_results._summary_runner(words)  # noqa: SLF001
    if (
        not runner
        or rtk
        or call.background(last)
        or call.negated(last)
        or call.unestablished(last)
        or not call.last_line_may_speak(last)
        or any(
            check_results._summary_runner(call.words[index][0]) == runner  # noqa: SLF001
            for index in call.checks[:-1]
        )
        or not check_results._last_line_summary(  # noqa: SLF001
            words,
            check_results._redacted(text),  # noqa: SLF001
            trailers=trailers,
        )
    ):
        return
    joiners = call.joiners()
    for index in call.checks[:-1]:
        run = added.get(index)
        if (
            run is None
            or run["result"] != "not-recorded"
            or run["background"]
            or call.negated(index)
            or call.unestablished(index)
            or _cannot_fail(call.words[index][0])
            or not all(joiner == "&&" for joiner in joiners[index:last])
        ):
            continue
        run.update(result="passed", result_source="chain", result_reason="")


def _cannot_fail(words: list[str]) -> bool:
    """A check whose own arguments make it exit 0 (`ruff check --exit-zero`): `&&` proves nothing
    of it, since it lets what follows run whatever it found."""
    return shell_checks._defeated_by_arguments(words) or _always_zero(words)  # noqa: SLF001


# Setup that cannot print, ahead of the first check (`_check_groups`). A summary-shaped line it
# printed would take the slot of a check that printed none (review, 2026-10-28: `echo OK;` and a
# health-check `curl` did), so only commands that print nothing by construction are admitted.
_QUIET_SETUP = frozenset({"mkdir", "touch", "cp", "mv", "rm", "rmdir", "chmod", "ln"})
_STDOUT_AWAY = frozenset({">", "1>", ">>", "1>>", "&>", "&>>"})


def _quiet_setup(call: _ShellCall, index: int) -> bool:
    part = call.parts[index]
    words = part.words
    if not words or (words[0] == "cd" and index not in call.printing_directories):
        return True
    if any(redirect.operator in _STDOUT_AWAY for redirect in part.redirects):
        return True
    if any(word in ("-v", "--verbose") for word in words[1:]):
        return False
    if words[0] in _QUIET_SETUP or (words[0] == "sed" and "-i" in words[1:]):
        return True
    # An agent's file edit: `python3 - <<'EOF' ... EOF`. Its script is not kept by the parser, so
    # the call's whole text must hold no print at all.
    return (
        bool(_PYTHON_RE.match(words[0]))
        and words[1:] == ["-"]
        and any(redirect.operator.startswith("<<") for redirect in part.redirects)
        and "print(" not in call.text
        and "stdout" not in call.text
    )


def _check_groups(call: _ShellCall) -> list[list[int]] | None:
    """The call's checks as `&&` groups, or None where its shape lets something else print.

    A group is checks joined by `&&` with nothing piped between them; after its last check only
    pipe filters may follow, then `;` (or a newline), `&&` or the end. Before the first check only
    setup that prints nothing may run (`_quiet_setup`): agents edit a file and test it in one call.
    After the first check a `cd` that prints nothing and an assignment may stand anywhere; any other
    command could print a line that reads as the next group's summary, so the call is not read.
    """
    if len(call.checks) < 2 or call.substituted:
        return None
    checks = set(call.checks)
    groups: list[list[int]] = []
    previous_joiner = ""
    previous_check = False
    first = min(checks)
    for index, part in enumerate(call.parts):
        if index < first:
            if not _quiet_setup(call, index):
                return None
            previous_joiner = part.joiner
            continue
        words = call.words[index][0]
        if index in checks:
            if (
                call.words[index][1]
                or call.background(index)
                or call.negated(index)
                or call.unestablished(index)
            ):
                return None
            if previous_check and previous_joiner == "&&" and groups:
                groups[-1].append(index)
            else:
                groups.append([index])
            previous_check = True
        elif (
            (previous_joiner == "|" and _pipe_filter(part))
            or not words
            or (words[0] == "cd" and index not in call.printing_directories)
        ):
            previous_check = False
        else:
            return None
        previous_joiner = ";" if part.joiner == "\n" else part.joiner
        if previous_joiner not in ("", ";", "&&", "|"):
            return None
    return groups if len(groups) > 1 else None


def _ordered_summaries(  # noqa: C901 - each early return is one way the lines can be ambiguous
    call: _ShellCall, text: str, added: Mapping[int, dict[str, Any]], *, trailers: bool = True
) -> None:
    """Results for `;`-separated checks, each from its own summary line, in order (owner,
    2026-10-28).

    Agents run `a | tail -2; b | tail -1; c && d | tail -1`, whose status is the last filter's and
    whose output is every block's tail in a row. Each group's last check takes the one summary line
    its own runner prints, and the checks `&&` joins ahead of it passed, as `_chain_passes` reads
    them. Read only when the lines are unambiguous: every group's last check has a runner, the lines
    any of the call's runners would print number exactly one per group, the k-th is group k's own,
    and the last ends the output. Anything else leaves every check as it was.
    """
    groups = _check_groups(call)
    if groups is None:
        return
    runners = [check_results._summary_runner(call.words[group[-1]][0]) for group in groups]  # noqa: SLF001
    if not all(runners):
        return
    # A runner repeated inside a group makes its last line ambiguous, as `_chain_passes` refuses:
    # `pytest a && pytest b | tail -1` prints a's failure when a fails and b never runs.
    if any(
        check_results._summary_runner(call.words[index][0]) == runner  # noqa: SLF001
        for group, runner in zip(groups, runners, strict=True)
        for index in group[:-1]
    ):
        return
    involved = {check_results._summary_runner(call.words[index][0]) for index in call.checks} - {""}  # noqa: SLF001
    lines = [
        _ANSI_RE.sub("", line).rstrip()
        for line in (
            check_results._without_trailer(check_results._redacted(text))  # noqa: SLF001
            if trailers
            else check_results._redacted(text)  # noqa: SLF001
        ).split("\n")
        if line.strip()
    ]
    trailing = _TRAILING_LINES.get(runners[-1])
    while trailing is not None and lines and trailing.match(lines[-1]):
        lines.pop()

    def summary_of(line: str, runner: str) -> str:
        passed, failed = _LAST_LINE_SUMMARIES[runner]
        if len(line) > _LAST_LINE_MAX:
            return ""
        return "failed" if failed.fullmatch(line) else "passed" if passed.fullmatch(line) else ""

    found = [
        at for at, line in enumerate(lines) if any(summary_of(line, runner) for runner in involved)
    ]
    if len(found) != len(groups) or not found or found[-1] != len(lines) - 1:
        return
    # Every group is read before any result is written, so a later group that does not match
    # leaves the earlier ones as they were too.
    updates: list[tuple[int, str, str]] = []
    start = 0
    for group, runner, at in zip(groups, runners, found, strict=True):
        last = group[-1]
        verdict = summary_of(lines[at], runner)
        block = lines[start : at + 1]
        start = at + 1
        if not verdict:
            return
        if verdict == "passed" and check_results._pass_is_refused(  # noqa: SLF001
            runner, block, call.words[last][0]
        ):
            verdict = ""
        updates.extend(
            (index, "passed", "chain")
            for index in group[:-1]
            if not _cannot_fail(call.words[index][0])
        )
        if verdict:
            updates.append((last, verdict, "summary"))
    for index, result, source in updates:
        run = added.get(index)
        if run is not None and run["result"] == "not-recorded":
            run.update(result=result, result_source=source, result_reason="")


def _written_path(raw: object, cwd: str, session_dir: str = "") -> str | None:
    """A written path relative to the session's directory, or None outside it.

    A relative `raw` is placed where the tool ran it, the record's own `cwd`;
    the result is read from the directory the session began in, because a `cd`
    moves every later record's `cwd` and the documented path is the session's
    ([DEC-23](docs/design-reading-a-session.md#dec-23-a-claude-code-sessions-record-of-its-checks-may-show-the-work)
    item 5, DRC-4884). Reading it from `cwd` published a bare filename for a
    session that had changed folder, and gave two subagents' `src/main.py` one
    identity (DRC-4755). Without a session directory it reads from `cwd`.
    """
    base = os.path.normpath(session_dir or cwd) if session_dir or cwd else ""
    if (
        not isinstance(raw, str)
        or not raw.strip()
        or not base
        or (not os.path.isabs(raw) and not cwd)
    ):
        return None
    target = os.path.normpath(raw if os.path.isabs(raw) else os.path.join(cwd, raw))
    try:
        relative = os.path.relpath(target, base)
    except ValueError:
        return None
    if relative == os.curdir or relative.split(os.sep)[0] == os.pardir:
        return None
    return relative.replace(os.sep, "/")


# The commands that take a file away from where it was, for the press alone: the record a harness's
# "goal met" verdict is tested against. A file a command removes cannot be read back from the
# writes the facts carry, and no write is published for it.
_REMOVING_COMMANDS = {"rm": "deleted", "unlink": "deleted", "rmdir": "deleted", "mv": "moved"}
_GLOB_MARKS = ("*", "?", "[", "{")


def _removed_targets(words: list[str]) -> list[tuple[str, str]]:
    """The operands one segment deletes or moves away, each with `deleted` or `moved`.

    A `mv` removes its sources and not its destination, and one that names its destination with a
    flag (`-t`) is not read, because which operands are sources is then the shell's. A glob is a
    set of files this scan cannot name. `git rm` is not read either: a shipped source names the
    git program only in the one probe the invocation oracle in `test_git_status` permits.
    """
    if not words:
        return []
    head, rest = words[0], words[1:]
    kind = _REMOVING_COMMANDS.get(head)
    if kind is None:
        return []
    operands: list[str] = []
    options_end = False
    for word in rest:
        if not options_end and word == "--":
            options_end = True
        elif not options_end and word.startswith("-"):
            if head == "mv" and (word == "-t" or word.startswith("--target")):
                return []
        else:
            operands.append(word)
    if kind == "moved":
        operands = operands[:-1]
    return [
        (operand, kind)
        for operand in operands
        if shell_lexer._placeable(operand) and not any(mark in operand for mark in _GLOB_MARKS)  # noqa: SLF001
    ]


class _ShellLaunch:
    """What one Bash call sent to the background, and nothing about its checks or its values."""

    def __init__(self, tool_input: dict[str, Any], *, moved: bool = False) -> None:
        command = tool_input.get("command")
        # The command as written, which `_quiet_setup` reads for a heredoc script's prints: the
        # parser keeps no heredoc body.
        self.text = command if isinstance(command, str) else ""
        self.all_background = tool_input.get("run_in_background") is True or moved
        # Unbalanced quoting is a syntax error, so the call is not run: nothing
        # of it is listed or published, and it still counts as a change, since
        # bash runs the complete lines before it (owner, 2026-09-25).
        self.unbalanced = False
        try:
            self.parts = list(shell_checks._call_parts_once(self.text))  # noqa: SLF001
        except Exception:  # noqa: BLE001 - any parser fault fails closed, as unbalanced does
            self.unbalanced, self.parts = True, []

    def launches(self) -> int:
        """Background launches: the call, or each `&`-ended list in it."""
        return 1 if self.all_background else sum(part.launches for part in self.parts)


class _ShellCall(_ShellLaunch):
    """One Bash call, split into segments, with the facts every rule reads."""

    def __init__(
        self,
        at: float,
        cwd: str,
        tool_input: dict[str, Any],
        *,
        moved: bool = False,
        declared: project_scripts.Declarations | None = None,
    ) -> None:
        super().__init__(tool_input, moved=moved)
        self.at = at
        self.words: list[tuple[list[str], bool]] = [(p.words, p.rtk) for p in self.parts]
        self.printing_directories: set[int] = set()
        self._titles: dict[str, list[str]] = {}
        self.directories, self.placed = self._directories(cwd)
        self.meaningful = [
            i for i, (words, _rtk) in enumerate(self.words) if words and words[0] != "cd"
        ]
        # An environment variable a segment sets (`export PATH=x; pytest`) steers every later
        # segment, which its own words do not show. A runner's own variable steers the runners it
        # can reach, and only from an export or its own segment (`_segment_steering`).
        steered_from = next(
            (
                i
                for i, part in enumerate(self.parts)
                if shell_checks._assigns_environment(part.assignments)  # noqa: SLF001
                or shell_checks._assigns_environment(part.raw)  # noqa: SLF001
            ),
            len(self.parts),
        )
        self.steering = shell_checks._segment_steering(self.parts)  # noqa: SLF001
        # A typed runner is held to what a declared one is: its own arguments and the variables
        # before it. The steering segment is itself refused, so `<`; a declared script reads `<=`
        # because it rechecks its own segment's words.
        candidates = [
            i
            for i in self.meaningful
            if not self.parts[i].over_limit
            and not self.parts[i].appends_args
            and not shell_checks._assigns_environment(self.parts[i].assignments)  # noqa: SLF001
        ]
        self.checks = [
            i
            for i in candidates
            if shell_checks._is_check(self.words[i][0])  # noqa: SLF001
            and i < steered_from
            and not shell_checks._family_reaches(  # noqa: SLF001
                self.steering[i], self.words[i][0], self.parts[i].raw
            )
            and not shell_checks._manager_steered(declared, self.words[i][0], self.parts[i].raw)  # noqa: SLF001
            and not shell_checks._defeated_by_arguments(self.words[i][0])  # noqa: SLF001
            and not self._declared_body_refuses(
                declared, i, self.directories[i] if self.placed[i] else ""
            )
        ]
        # A declared script is a check, and still a change: its body is not run through this
        # reader, so it ages earlier passes as any command whose effects are not known does
        # (`changes`, `changes_later_in_call`). It is not in `changing_others`, which would stop
        # its own output from being read as the call's one check's.
        self.declared_checks = [
            i
            for i in candidates
            if i not in self.checks
            and i <= steered_from
            and self.placed[i]
            and shell_checks._declared_check(  # noqa: SLF001
                declared,
                self.directories[i],
                self.words[i][0],
                self.parts[i].raw,
                self.steering[i],
            )
        ]
        # A command the reader listed is one too, and the page says it counted because they did.
        self.listed_checks = {
            i
            for i in candidates
            if i not in self.checks
            and i not in self.declared_checks
            and i <= steered_from
            and shell_checks._listed_check(  # noqa: SLF001
                declared,
                self.words[i][0],
                self.parts[i].raw,
                self.directories[i] if self.placed[i] else "",
                self.steering[i],
            )
        }
        self.declared_checks = sorted([*self.declared_checks, *self.listed_checks])
        self.checks = sorted([*self.checks, *self.declared_checks])
        # A check's own redirection into a file is a recorded write by the call
        # (DRC-4709), each target read from the directory its segment ran in,
        # or the group's or wrapper's start for their own (review W3).
        self.redirect_writes = [
            (i, target, at)
            for i in self.checks
            for redirects, at in (
                (shell_checks._without(self.parts[i].redirects, self.parts[i].outer), i),  # noqa: SLF001
                *(([r], at) for r, at in self.parts[i].outer),
            )
            for target in shell_lexer._file_targets(redirects)  # noqa: SLF001
        ]
        # Every value masking hides anywhere in the call, as the tail scrub
        # reads them (review W1). Deliberately not pytest-aware: the scrub keeps
        # the unconditional `-p` mask, so a shown `-p no:<plugin>` can still be
        # erased from an echoed output tail (it fails closed).
        self.redactions = recognition.Redactions()
        self.masked_values = _CallValues()
        for part in self.parts:
            aliases = redaction_words.masked_values(list(part.raw), results=self.redactions)
            self.masked_values.update(aliases, part.hidden_values)
            self.masked_values.earlier.update(aliases.earlier, part.hidden_values)
            self.masked_values.added.update(aliases.added, part.hidden_added)
            self.masked_values.late.update(aliases.late, part.hidden_late)
            self.masked_values.nested.update(aliases.nested, part.hidden_nested)
        self.masked = {
            piece
            for value in (
                *self.masked_values,
                *self.masked_values.added,
                *self.masked_values.late,
                *self.masked_values.nested,
            )
            for piece in (value, *value.split())
            if len(piece) >= _SCRUB_MIN_CHARS
        }
        self.fixers = [i for i in self.meaningful if shell_checks._is_fixer(self.words[i][0])]  # noqa: SLF001
        self.changing_others = [
            i for i in self.meaningful if i not in self.checks and not self._reads_only(i)
        ]
        # A changing substitution runs even in a check's own arguments or an
        # assignment-only segment (review, 2026-09-27; DRC-4724).
        self.substituted = [i for i, part in enumerate(self.parts) if part.hides_change]
        self.removals = [
            (i, target, kind)
            for i in self.meaningful
            for target, kind in _removed_targets(self.words[i][0])
        ]
        # `> build/output` alone truncates the file: no words, but a write. So does a `cd` that
        # carries one (`cd sub > out`): the directory shortcut that keeps a `cd` out of
        # `meaningful` is for the move, never for the file its redirection opens.
        self.substituted += [
            i
            for i, part in enumerate(self.parts)
            if (not part.words or part.words[0] == "cd")
            and shell_lexer._writes_a_file(part.redirects)  # noqa: SLF001
        ]

    def _declared_body_refuses(
        self, declared: project_scripts.Declarations | None, index: int, directory: str
    ) -> bool:
        """Whether a closed-list name is also a script the project declares, and that body is
        not a check. The list names the usual runner behind `pnpm test`; a project that declares
        its own `test` made it something else, so its body decides (`echo skipped`, `true` and a
        snapshot-updating run are not checks). Where nothing is declared or read, the list
        stands."""
        if declared is None or not directory or not declared.at(directory):
            return False
        words = self.words[index][0]
        if words[:1] in (["npm"], ["pnpm"], ["yarn"]) and words[1:2] == ["test"]:
            words = [words[0], "run", *words[1:]]
        steered = shell_checks._steers_a_script(self.parts[index].raw, words, self.steering[index])  # noqa: SLF001
        invoked = None if steered else shell_checks._script_invocation(words, deciding=True)  # noqa: SLF001
        if invoked is None:
            return False
        kind, names = invoked
        script = declared.kind(kind)
        if not any(name in script for name in names):
            return False
        return not all(shell_checks._script_is_check(declared, kind, name) for name in names)  # noqa: SLF001

    def _reads_only(self, index: int) -> bool:
        part = self.parts[index]
        return (
            not part.over_limit
            and not part.hides_change
            and shell_lexer._reads_only(part.redirects, part.words)  # noqa: SLF001
        )

    def _directories(self, cwd: str) -> tuple[list[str], list[bool]]:
        """The directory each segment runs in, following the call's `cd`s, and
        whether it is known as a path.

        A `cd` the shell resolves at run time (`~`, `$VAR`, a substitution, no
        argument, `-`) and `pushd` or `popd` leave it unknown until a literal
        absolute `cd`, or the close of the group, places it again (review W2).
        The directory string still names the check, as it always did.
        """
        current, known, cdpath = cwd, bool(cwd), False
        found: list[str] = []
        placed: list[bool] = []
        entered: list[tuple[str, bool, bool]] = []
        conditions: list[tuple[str, bool, bool]] = []
        # Where each open loop body started: its `cd` runs again on the next turn, from where
        # the last one ended, and the loop may not run at all.
        loops: list[str] = []
        detached: tuple[str, bool, bool] | None = None
        for index, part in enumerate(self.parts):
            if detached is not None and not part.background:
                current, known, cdpath = detached
                detached = None
            if part.background and detached is None:
                detached = current, known, cdpath
            entered.extend([(current, known, cdpath)] * part.opens)
            current, known, cdpath = _conditional_directory(
                (current, known, cdpath), conditions, part.syntax
            )
            loops.extend([current] * part.syntax.count("do"))
            found.append(current)
            placed.append(known)
            words = part.words
            assigned = next((word[7:] for word in part.raw if word.startswith("CDPATH=")), None)
            if assigned is not None and (not words or words[:1] == ["export"]):
                cdpath = bool(assigned)
            piped = part.joiner == "|" or (index > 0 and self.parts[index - 1].joiner == "|")
            if words[:1] == ["cd"] and not piped:
                lookup = cdpath if assigned is None else bool(assigned)
                if "-" in words[1:] or (lookup and words[1:] and not os.path.isabs(words[-1])):
                    self.printing_directories.add(index)
                if lookup and words[1:] and not os.path.isabs(words[-1]):
                    known = False
                current, known = _changed_directory(current, known, words[1:])
                known = known and not (loops and not os.path.isabs(words[-1]))
            elif words[:1] in (["pushd"], ["popd"]):
                known = False
            for _ in range(part.closes):
                current, known, cdpath = entered.pop()
            known = _after_loops(loops, part.syntax.count("done"), current, known)
        return found, placed

    def written_path(self, target: str, at: int, cwd: str, session_dir: str = "") -> str | None:
        """A check's redirect target relative to the session's directory, or
        None where it is not published: outside it, decided by the shell,
        under an unknown directory, or holding a value the line masks."""
        if (
            not shell_lexer._placeable(target)  # noqa: SLF001
            or redaction_words.mask_words([target]) != [target]
            or any(value in target for value in self.masked)
            or (not os.path.isabs(target) and not self.placed[at])
        ):
            return None
        return _written_path(os.path.join(self.directories[at] or "/", target), cwd, session_dir)

    def _raw_prefixes(self) -> tuple[list[int], int, int]:
        """Where each segment's raw words start in the call's raw words in order, the first
        segment whose command is `eval` or a variable, and the count of raw words before the first
        that sets a variable pointing `gh` elsewhere (-1 when none). Built once per call, and
        holding positions instead of the words, so a call of thousands of polls costs a pass."""
        cached = self.__dict__.get("_raw_prefix")
        if cached is None:
            starts: list[int] = []
            first_decided = len(self.parts)
            first_environment = -1
            total = 0
            for at, part in enumerate(self.parts):
                starts.append(total)
                if first_decided == len(self.parts) and shell_checks._decides_the_command(  # noqa: SLF001
                    list(part.raw)
                ):
                    first_decided = at
                if first_environment < 0:
                    found = next(
                        (
                            i
                            for i, word in enumerate(part.raw)
                            if ci_read.sets_poll_environment(word)
                        ),
                        None,
                    )
                    if found is not None:
                        first_environment = total + found
                total += len(part.raw)
            cached = self.__dict__["_raw_prefix"] = (starts, first_decided, first_environment)
        return cached

    def environment_set_before(self, index: int) -> bool:
        """Whether an earlier segment sets `GH_REPO`, `GH_HOST` or the enterprise token."""
        starts, _decided, first = self._raw_prefixes()
        return 0 <= first < starts[index]

    def directory_decided_before(self, index: int) -> bool:
        """Whether an earlier segment runs `eval` or a variable's value, so no directory the call
        names for this one can be relied on."""
        return self._raw_prefixes()[1] < index

    def joiners(self) -> list[str]:
        cached = self.__dict__.get("_joiners")
        if cached is None:
            cached = self.__dict__["_joiners"] = [part.joiner for part in self.parts]
        return cached

    def _forced_from(self) -> list[bool]:
        """Per segment, whether it or any later one forces the call's status to 0. One backward
        pass: asking each segment to rescan the ones after it was quadratic, a minute on a
        100,000-character command."""
        cached = self.__dict__.get("_forced")
        if cached is None:
            joiners = self.joiners()
            count = len(self.parts)
            cached = [False] * (count + 1)
            for j in range(count - 1, 0, -1):
                cached[j] = cached[j + 1] or (
                    joiners[j - 1] in ("||", ";", "\n") and _always_zero(self.parts[j].words)
                )
            self.__dict__["_forced"] = cached
        return cached

    def output_attributable(self) -> bool:
        """A read-only command may print its own summary; only pipe filters
        preserve the check's output provenance (DRC-4733)."""
        if len(self.checks) != 1 or self.changing_others or self.substituted:
            return False
        check = self.checks[0]
        return all(
            i == check
            or (i < check and not words)
            or (
                i < check
                and words[0] == "cd"
                and i not in self.printing_directories
                and all(shell_lexer._placeable(word) for word in words[1:])  # noqa: SLF001
            )
            or (
                i > check
                and all(part.joiner == "|" for part in self.parts[check:i])
                and _pipe_filter(self.parts[i])
                and self._reads_only(i)
            )
            for i, (words, _rtk) in enumerate(self.words)
        )

    def last_line_may_speak(self, index: int) -> bool:
        """Whether the last line of the output can be this check's own summary: it is the last
        check, nothing follows it but pipe filters, and no substitution may have printed.
        Setup commands before it may print freely, because only the last line is read.
        """
        if not self.checks or index != self.checks[-1] or self.substituted:
            return False
        return all(
            all(part.joiner == "|" for part in self.parts[index:i])
            and _pipe_filter(self.parts[i])
            and self._reads_only(i)
            for i in range(index + 1, len(self.words))
        )

    def unattributed_reason(self, index: int) -> str:
        """The rule that keeps this check's output from speaking for it, as a
        token in `CHECK_NOT_RECORDED_REASONS`. Read in the order a reader meets
        them: several checks, then a directory the shell places at run time, then
        a pipe, and last any other command that may print beside the check."""
        if len(self.checks) != 1:
            return "several_checks"
        for words, _rtk in self.words[:index]:
            if words[:1] == ["cd"] and not all(shell_lexer._placeable(word) for word in words[1:]):  # noqa: SLF001
                return "directory_not_placeable"
        if any(part.joiner == "|" for part in self.parts):
            return "piped_beside_other_commands"
        return "printed_beside_other_commands"

    def background(self, index: int) -> bool:
        return self.all_background or self.parts[index].background

    def negated(self, index: int) -> bool:
        """Whether `!` inverts the segment's exit status. A negated check has no recorded
        result: the flag and the summary no longer say whether the code is sound."""
        if "!" in self.parts[index].syntax:
            return True
        first = self.__dict__.get("_first_negating")
        if first is None:
            first = self.__dict__["_first_negating"] = next(
                (at for at, part in enumerate(self.parts) if self._negates_group(part)),
                len(self.parts),
            )
        return first < index

    @staticmethod
    def _negates_group(part: _Part) -> bool:
        """Whether `!` on this part governs a group it opens, so the parts after it are inside
        the negation. Where the group ends is not tracked: reading the rest of the call as
        negated errs toward "not recorded", which is the safe answer."""
        syntax = part.syntax
        if "!" not in syntax:
            return False
        if part.opens > part.closes:
            return True
        bang = syntax.index("!")
        return part.words[:1] == ["for"] or any(
            word in syntax[bang + 1 :] for word in ("{", "if", "while", "until")
        )

    def unestablished(self, index: int) -> bool:
        """Whether a `||` before the segment leaves its execution unknown."""
        first = self.__dict__.get("_first_or")
        if first is None:
            joiners = self.joiners()
            first = self.__dict__["_first_or"] = (
                joiners.index("||") if "||" in joiners else len(joiners)
            )
        return first < index

    def title_ordinal(self, title: str, identity: str) -> int:
        """Which of this call's segments of the same line, in different places, this one is.

        Two directories running one line (`cd a && pytest -q; cd b && pytest -q`) are two
        facts with one title, record and time, and so one fact id. The first of a title is 0 and
        a segment that merges with an earlier one by identity shares its number, so a call with
        no repeated line keeps the id it had.
        """
        seen = self._titles.setdefault(title, [])
        if identity not in seen:
            seen.append(identity)
        return seen.index(identity)

    def status_masked(self, index: int) -> bool:
        """Whether a later segment forces the call's exit status to 0 (`|| true`, `; true`,
        `; exit 0`), so the status no longer says whether this segment failed."""
        return self._forced_from()[index + 1]

    def changes(self) -> bool:
        """Whether any segment may change files without a recorded write."""
        return bool(
            self.unbalanced
            or self.fixers
            or self.changing_others
            or self.declared_checks
            or self.substituted
        )

    def background_checks(self) -> tuple[int, list[tuple[ci_read.Poll, str]]]:
        """Bind polls at listing time, when all created pull requests are known."""
        tests = 0
        polls = []
        for i in self.meaningful:
            if not self.background(i):
                continue
            if i in self.checks:
                tests += 1
            elif self._reads_only(i) and (poll := self.poll(i)[1]) is not None:
                polls.append((poll, self.poll_directory(i)))
        return tests, polls

    def poll(self, index: int) -> tuple[str, ci_read.Poll | None]:
        return ci_read.recorded_poll(
            self.words[index][0],
            self.parts[index].raw,
            earlier_sets_environment=self.environment_set_before(index),
        )

    def poll_directory(self, index: int) -> str:
        return (
            self.directories[index]
            if self.placed[index] and not self.directory_decided_before(index)
            else ""
        )


class _CiBinding:
    """What a recorded CI poll is checked against: the folder's remote and the session's records.

    A poll counts only when it reads the session's own repository and, where it names one, a pull
    request or branch the session is bound to
    ([DEC-29](docs/design-reading-a-session.md#amended-2026-10-28-owner-a-ci-poll-counts-only-when-it-reads-the-sessions-own-pull-request)).
    Both reads are lazy, so only a poll or a creation with a repository to check can request a
    remote, and only a poll reads the session records. Without a remote no poll binds.
    """

    def __init__(
        self,
        config: RuntimeConfig,
        transcript_path: str,
        goal_texts: Iterable[str] = (),
        remotes: git_status.StampCache | None = None,
        *,
        claude_records: bool = True,
    ) -> None:
        self._config = config
        self._transcript_path = transcript_path
        self._shared = remotes
        self.goal_texts = tuple(text for text in goal_texts if text)
        self._remotes: dict[str, tuple[str, str]] = {}
        self._frozen_remotes: dict[str, tuple[str, str]] | None = None
        # `ci_read.scan_records` reads Claude Code's `pr-link` rows and `gitOperation` results. A
        # Codex rollout writes neither, so a Codex poll binds through the goal's own link alone.
        self._records: tuple[tuple[tuple[str, int], ...], tuple[str, ...]] | None = (
            None if claude_records else ((), ())
        )

    @classmethod
    def frozen(
        cls,
        config: RuntimeConfig,
        goal_texts: tuple[str, ...],
        recorded: tuple[tuple[tuple[str, int], ...], tuple[str, ...]],
        remotes: Mapping[str, tuple[str, str]],
    ) -> _CiBinding:
        """An independently owned binding with no lazy source or probe fallback."""
        binding = cls(config, "", goal_texts, claude_records=False)
        binding._records = recorded
        binding._frozen_remotes = dict(remotes)
        return binding

    def _remote(self, cwd: str) -> tuple[str, str]:
        if self._frozen_remotes is not None:
            return self._frozen_remotes.get(cwd, ("", ""))
        if cwd not in self._remotes:
            self._remotes[cwd] = ci_read.folder_remote(self._config, cwd, self._shared)
        return self._remotes[cwd]

    def _same_checkout(self, cwd: str, session_dir: str, remote: tuple[str, str]) -> bool:
        """Whether a poll run in `cwd` reads the session's repository where it names none.

        The call's own directory is the session folder, or a checkout of the same remote (a
        worktree or subdirectory). Another clone, or a directory that cannot be placed (empty),
        reads some other repository.
        """
        if not cwd:
            return False
        if os.path.normpath(cwd) == os.path.normpath(session_dir):
            return True
        there = self._remote(cwd)
        return there[1] != "" and (there[0].lower(), there[1].lower()) == (
            remote[0].lower(),
            remote[1].lower(),
        )

    def bound(
        self,
        poll: ci_read.Poll,
        cwd: str,
        session_dir: str,
        created: Iterable[tuple[str, int]],
    ) -> bool:
        """Whether the poll reads the session folder's own repository and pull request.

        The repository is always the session folder's `origin`. A poll that names one is decided
        by it alone, wherever the call ran; one that names none reads the call's directory, which
        must be the session folder or a checkout of the same remote. Git runs only in the session
        folder and in a directory a poll was placed in.
        """
        if not self._config.git_probe_enabled or not session_dir:
            return False
        remote = self._remote(session_dir)
        if not poll.repository and not self._same_checkout(cwd, session_dir, remote):
            return False
        if self._records is None:
            self._records = ci_read.scan_records(self._config, self._transcript_path)
        links, pushes = self._records
        return ci_read.poll_bound(poll, remote, self.goal_texts, (*links, *created), pushes)
