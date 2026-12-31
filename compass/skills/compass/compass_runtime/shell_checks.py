"""Which commands are checks, and what stops one from counting as a check that ran."""

from __future__ import annotations

import os
import re
from functools import lru_cache
from typing import TYPE_CHECKING, Final, NamedTuple

from . import command_reads, project_scripts, reader_checks, shell_lexer
from .redaction import words as redaction_words
from .shell_lexer import (
    _ASSIGNMENT_RE,
    _OPAQUE_WORD,
    _PYTHON_RE,
    _UNREAD_BODY,
    _ShellLexer,
    _Unbalanced,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

    from .shell_lexer import _Redirect


# The shell `-c` wrappers the owner ruled on 2026-09-25: a closed option set,
# and at most two wrappers deep. Anything else leaves the segment unread.
_SHELLS = frozenset({"bash", "sh", "zsh"})
# `x` is left out: xtrace echoes every word, a masked value included, into the
# output tail the prompt row carries (review, 2026-09-27).
_SHELL_FLAGS_RE = re.compile(r"^-[eulc]+$")
_SHELL_LONG_OPTIONS = frozenset({"--login", "--noprofile", "--norc"})
_SHELL_WRAPPER_DEPTH = 2
# Runners named by their first word, by their first two, and by three.
_CHECK_WORDS = frozenset(
    {
        "pytest", "py.test", "nose2", "tox", "nox", "jest", "vitest", "mocha", "rspec",
        "phpunit", "ctest", "flake8", "pylint", "eslint", "stylelint", "golangci-lint",
        "rubocop", "shellcheck", "mypy", "pyright", "tsc", "test-storybook",
    }
)  # fmt: skip
_CHECK_PAIRS = frozenset(
    {
        ("npm", "test"), ("pnpm", "test"), ("yarn", "test"), ("bun", "test"),
        ("deno", "test"), ("go", "test"), ("cargo", "test"), ("cargo", "nextest"),
        ("mvn", "test"), ("gradle", "test"), ("./gradlew", "test"), ("dotnet", "test"),
        ("rake", "test"), ("swift", "test"), ("make", "test"), ("make", "check"),
        ("pnpm", "build"), ("yarn", "build"), ("cargo", "build"), ("go", "build"),
        ("make", "build"), ("mvn", "package"), ("gradle", "build"), ("./gradlew", "build"),
        ("dotnet", "build"), ("swift", "build"), ("vite", "build"), ("ruff", "check"),
        ("cargo", "clippy"), ("cargo", "check"), ("go", "vet"), ("biome", "check"), ("biome", "ci"),
        ("storybook", "test"), ("gradle", "check"), ("./gradlew", "check"),
        ("pnpm", "test:stories"), ("yarn", "test:stories"),
    }
)  # fmt: skip
_CHECK_TRIPLES = frozenset(
    {
        ("bundle", "exec", "rspec"), ("npm", "run", "test"), ("pnpm", "run", "test"),
        ("npm", "run", "build"), ("pnpm", "run", "build"), ("bun", "run", "build"),
        ("npm", "run", "test:stories"), ("pnpm", "run", "test:stories"),
        ("yarn", "run", "test:stories"),
    }
)  # fmt: skip
# Runners that are checks only with `--check` among their words.
_CHECK_FLAGGED = frozenset({("black",), ("prettier",), ("ruff", "format")})
# A check that rewrites files is a change too, and ages every pass, its own
# included (review, 2026-09-24).
_FIX_FLAGS = frozenset({"--fix", "--write", "--fix-only", "--unsafe-fixes"})
# Runners that are fixers only with their own spellings of it, which another runner may use for
# something else (`-u` is a user for `curl`). Biome's `--apply` and `--unsafe` rewrite files, and
# a storybook test run with `-u` rewrites its snapshots:
# [DEC-23](docs/design-reading-a-session.md#amended-2026-10-28-owner-biome-storybook-and-gradle-check-runners-join-the-closed-list)  # noqa: E501
_RUNNER_FIX_FLAGS = {
    "biome": frozenset({"--write", "--fix", "--apply", "--apply-unsafe", "--unsafe"}),
    "storybook": frozenset(
        {"-u", "--update", "--update-snapshots", "--updateSnapshot", "--update-snapshot"}
    ),
    "test-storybook": frozenset({"-u", "--updateSnapshot", "--update-snapshot"}),
}
_INTERPRETERS = frozenset({"node", "bash", "sh", "zsh"})
_SHELL_BUILTINS = frozenset({"test", "[", "[["})


# `pnpm biome check` is `pnpm exec biome check`, and a bare `pnpm biome` or `pnpm storybook dev`
# is not a runner, so these are matched as pairs.
_SHORTHAND_PAIRS = frozenset({("biome", "check"), ("biome", "ci"), ("storybook", "test")})


def _is_pnpm_shorthand(words: list[str]) -> bool:
    """`pnpm vitest` is `pnpm exec vitest` for a closed runner (owner, 2026-10-23;
    [DEC-23](docs/design-reading-a-session.md#amended-2026-10-23-owner-pnpm-shorthand-for-a-closed-runner-is-a-check))."""
    return (
        words[:1] == ["pnpm"]
        and words[1:2] != []
        and (words[1] in _CHECK_WORDS or tuple(words[1:3]) in _SHORTHAND_PAIRS)
    )


def _cd_behind(words: list[str]) -> list[str] | None:
    """The `cd` words behind `command` and `builtin`, which run the builtin all the same.

    Left as wrapped words, `command cd /elsewhere` read as a program that moved nothing, and a CI
    poll after it was bound to the directory it never ran in.
    """
    at = 0
    while at < len(words) and words[at] in ("command", "builtin", "-p", "--"):
        at += 1
    return words[at:] if at and words[at : at + 1] == ["cd"] else None


def _decides_the_command(words: list[str]) -> bool:
    """Whether the segment's command is `eval`, `source`, `.` or a variable's value: text or a
    file this reading cannot see, which may have moved the shell anywhere."""
    for word in words:
        if _ASSIGNMENT_RE.match(word) or os.path.basename(word) in command_reads.LAUNCH_WRAPPERS:
            continue
        if word in ("-p", "--"):
            continue
        # `source` and `.` run a file this reading cannot see, which can `cd` or set any variable.
        return os.path.basename(word) in ("eval", "source", ".") or word.startswith(("$", "`"))
    return False


def _stripped(words: list[str]) -> command_reads.StrippedCommand:
    command = command_reads.strip_wrappers(words, shorthand=_is_pnpm_shorthand)
    if command.over_limit:
        return command
    return command._replace(words=_cd_behind(command.words) or command.words)


def _strip_runner_prefix(words: list[str]) -> list[str]:
    command = _stripped(words)
    return [] if command.over_limit else command.words


def _shell_wrapper_line(words: list[str]) -> tuple[str, int] | None:
    """The command string of `bash -c '…'`, `sh -c`, `zsh -c` or `bash -lc`
    under the closed option set, and its word index; otherwise None. Words
    after it are `$0` and positional arguments, neither matched nor published."""
    if not words or os.path.basename(words[0]) not in _SHELLS:
        return None
    rest = words[1:]
    while rest:
        if rest[0] in _SHELL_LONG_OPTIONS:
            rest = rest[1:]
        elif rest[:2] == ["-o", "pipefail"]:
            rest = rest[2:]
        elif _SHELL_FLAGS_RE.match(rest[0]):
            if "c" in rest[0]:
                return (rest[1], len(words) - len(rest) + 1) if len(rest) > 1 else None
            rest = rest[1:]
        else:
            return None
    return None


class _Part(NamedTuple):
    """One segment of a call after wrappers are spliced: what every rule reads."""

    words: list[str]
    rtk: bool
    joiner: str
    redirects: list[_Redirect]
    # A substitution in it runs something that is not read-only.
    hides_change: bool
    background: bool
    # Background launches this part ends: its own `&`, and an inner one a
    # wrapper's splice would otherwise overwrite.
    launches: int
    # Subshells and wrappers entered at this part and left after it: a `cd`
    # inside either does not carry past it (DRC-4724).
    opens: int
    closes: int
    # A group's or a wrapper's own redirections, each with the index of the
    # part whose starting directory the outer shell opens it in (review W3).
    # They are in `redirects` as well, for every other rule.
    outer: tuple[tuple[_Redirect, int], ...] = ()
    # The segment's words before any stripping, assignments included, and a
    # wrapper's own words on its first inner part: what masking may hide.
    raw: tuple[str, ...] = ()
    syntax: tuple[str, ...] = ()
    # Named values in executed substitutions can be echoed into the same tail.
    hidden_values: tuple[str, ...] = ()
    # The request header values among them, which are searched for after the rest.
    hidden_added: tuple[str, ...] = ()
    # And those of the last header step, a list of their own.
    hidden_late: tuple[str, ...] = ()
    # And the nested logins cut at their option's closing quote.
    hidden_nested: tuple[str, ...] = ()
    has_substitution: bool = False
    over_limit: bool = False
    overflow_title: str = ""
    assignments: tuple[str, ...] = ()
    appends_args: bool = False


def _body_facts(
    body: str,
) -> tuple[bool, tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """A substitution's effects and masked values, under the same segment rules.

    The text stays private: only its named values reach the call's tail scrub. Request header
    values and nested logins come apart from the rest, as `EchoValues` keeps them.
    """
    if body == _UNREAD_BODY:
        return False, (), (), (), ()
    try:
        parts = _call_parts(body)
    except _Unbalanced:
        return False, (), (), (), ()
    reads = all(
        not part.over_limit
        and not part.hides_change
        and not shell_lexer._writes_a_file(part.redirects)  # noqa: SLF001
        and (
            not part.words
            or part.words[0] == "cd"
            or (not _is_check(part.words) and shell_lexer._reads_only(part.redirects, part.words))  # noqa: SLF001
        )
        for part in parts
    )
    masked: list[str] = []
    added: list[str] = []
    late: list[str] = []
    nested: list[str] = []
    for part in parts:
        values = redaction_words.masked_values(list(part.raw))
        masked.extend((*values, *part.hidden_values))
        added.extend((*values.added, *part.hidden_added))
        late.extend((*values.late, *part.hidden_late))
        nested.extend((*values.nested, *part.hidden_nested))
    return reads, tuple(masked), tuple(added), tuple(late), tuple(nested)


# A memo keyed by the command text is process-wide, so it holds whatever text a session ran. A
# long call (a pasted script, a generated heredoc) is the one that costs memory and rarely repeats,
# so only a call this short is remembered and a longer one is parsed each time it is asked for.
_MEMO_MAX_CHARS: Final = 2048


def _call_parts_once(text: str) -> tuple[_Part, ...]:
    """`_call_parts` for a whole Bash call, remembered by its text when the text is short.

    The call is parsed for its facts and again for the names it writes, and the second parse
    doubled the cost of every call once a reader listed a path script. A failed parse raises
    and is not remembered. Callers read the segments and never change them.
    """
    if len(text) > _MEMO_MAX_CHARS:
        return tuple(_call_parts(text))
    return _call_parts_memo(text)


@lru_cache(maxsize=512)
def _call_parts_memo(text: str) -> tuple[_Part, ...]:
    return tuple(_call_parts(text))


def _call_parts(text: str, depth: int = 0) -> list[_Part]:
    """The call's segments, each shell `-c` wrapper replaced by its inner
    segments (owner, 2026-09-25).

    Splice, not wrap: the last inner segment takes the wrapper's joiner, so
    every existing attribution rule applies unchanged and only ever withholds.
    Background is decided per level before splicing, since an inner `;` must
    not end an outer list that `&` sent to the background. The wrapper's own
    redirections apply to every inner segment, since they redirect the shell.
    """
    segments = _ShellLexer(text).segments()
    parts: list[_Part] = []
    first_part: list[int] = []
    for segment, background in zip(
        segments,
        shell_lexer._backgrounds([s.joiner for s in segments]),  # noqa: SLF001
        strict=True,
    ):
        first_part.append(len(parts))
        outer = tuple((redirect, first_part[at]) for redirect, at in segment.outer)
        command = _stripped(segment.words)
        overflow_title = ""
        if command.over_limit:
            # Keep a nonempty opaque command for change tracking. Only the title
            # masker needs the program boundary beyond the fourth launcher.
            at = command.overflow_start
            suffix = segment.words[at:]
            overflow_title = shell_lexer._command_line(  # noqa: SLF001
                [*segment.words[:at], *redaction_words._base_words(suffix)]  # noqa: SLF001
            )
            words, rtk = [_OPAQUE_WORD], False
        else:
            words, rtk = command.words, command.filtered
        bodies = [_body_facts(body) for body in segment.bodies]
        hides = not all(facts[0] for facts in bodies)
        hidden_values = tuple(value for facts in bodies for value in facts[1])
        hidden_added = tuple(value for facts in bodies for value in facts[2])
        hidden_late = tuple(value for facts in bodies for value in facts[3])
        hidden_nested = tuple(value for facts in bodies for value in facts[4])
        inner = _shell_wrapper_line(words) if depth < _SHELL_WRAPPER_DEPTH else None
        try:
            spliced = _call_parts(inner[0], depth + 1) if inner is not None else []
        except _Unbalanced:
            # The inner shell fails and the rest of the call runs: only this
            # segment is unread, and it stays a change (review, 2026-09-27).
            spliced = []
        launches = int(segment.joiner == "&")
        if not spliced:
            parts.append(
                _Part(words, rtk, segment.joiner, segment.redirects, hides, background,
                      launches, segment.opens, segment.closes, outer, tuple(segment.words),
                      segment.syntax, hidden_values, hidden_added, hidden_late, hidden_nested,
                      bool(bodies), command.over_limit, overflow_title, command.assignments,
                      command.appends_args)
            )  # fmt: skip
            continue
        last, offset = len(spliced) - 1, len(parts)
        # The wrapper's own redirections open where the wrapper started.
        wrapper = tuple((r, offset) for r in _without(segment.redirects, segment.outer))
        # Its script is parsed into inner words below. Treating that entire
        # script as one assignment also masks ordinary runner/summary words.
        script = len(segment.words) - len(words) + inner[1] if inner else 0
        outer_words = [*segment.words[:script], *segment.words[script + 1 :]]
        parts.extend(
            part._replace(
                outer=(*((r, at + offset) for r, at in part.outer), *outer, *wrapper),
                raw=(*outer_words, *part.raw) if index == 0 else part.raw,
                assignments=(*command.assignments, *part.assignments),
                hidden_values=(*hidden_values, *part.hidden_values)
                if index == 0
                else part.hidden_values,
                hidden_added=(*hidden_added, *part.hidden_added)
                if index == 0
                else part.hidden_added,
                hidden_late=(*hidden_late, *part.hidden_late) if index == 0 else part.hidden_late,
                hidden_nested=(*hidden_nested, *part.hidden_nested)
                if index == 0
                else part.hidden_nested,
                syntax=(*segment.syntax, *part.syntax) if index == 0 else part.syntax,
                rtk=part.rtk or rtk,
                joiner=segment.joiner if index == last else part.joiner,
                redirects=[*part.redirects, *segment.redirects],
                hides_change=part.hides_change or hides,
                has_substitution=part.has_substitution or bool(bodies),
                background=part.background or background,
                launches=part.launches + (launches if index == last else 0),
                opens=part.opens + (index == 0) * (1 + segment.opens),
                closes=part.closes + (index == last) * (1 + segment.closes),
            )
            for index, part in enumerate(spliced)
        )
    return parts


def _without(redirects: list[_Redirect], outer: Iterable[tuple[_Redirect, int]]) -> list[_Redirect]:
    """`redirects` with one occurrence of each outer redirection taken out."""
    left = list(redirects)
    for redirect, _at in outer:
        left.remove(redirect)
    return left


def _names_a_test_file(word: str) -> bool:
    """`test` or `tests` as a whole word of a file name, split on `_`, `-` and `.`.

    Owner, 2026-09-24: `run_tests.py` and `test.sh` count, and `runtests.py` and
    `fetch_latest_creds.py` do not.
    """
    name = os.path.basename(word).lower()
    return bool(set(re.split(r"[_.-]", name)) & {"test", "tests"}) and ("/" in word or "." in name)


def _runner_words(words: list[str]) -> list[str]:
    """The words with an interpreter or runner path shed to its name."""
    if _is_pnpm_shorthand(words):
        words = words[1:]
    name = os.path.basename(words[0])
    if "/" in words[0] and (
        _PYTHON_RE.match(name) or name in _INTERPRETERS or name in _CHECK_WORDS
    ):
        return [name, *words[1:]]
    return words


def _is_named_runner(words: list[str]) -> bool:
    if _PYTHON_RE.match(words[0]):
        return words[1:3] in (["-m", "pytest"], ["-m", "unittest"])
    if (
        words[0] in _CHECK_WORDS
        or tuple(words[:2]) in _CHECK_PAIRS
        or tuple(words[:3]) in _CHECK_TRIPLES
    ):
        return True
    flagged = tuple(words[:1]) in _CHECK_FLAGGED or tuple(words[:2]) in _CHECK_FLAGGED
    return flagged and "--check" in words


def _is_test_program(words: list[str]) -> bool:
    """A program file whose name has `test` or `tests` as a word, run directly or
    by an interpreter; and `node --test`."""
    first = words[0]
    if first == "node" and "--test" in words:
        return True
    if _PYTHON_RE.match(first) or first in _INTERPRETERS:
        return len(words) > 1 and not words[1].startswith("-") and _names_a_test_file(words[1])
    return _names_a_test_file(first)


def _is_check(words: list[str]) -> bool:
    """Whether a stripped segment's runner is on the ruling's closed list."""
    if not words or words[0] in _SHELL_BUILTINS:
        return False
    words = _runner_words(words)
    return _is_named_runner(words) or _is_test_program(words)


# A project's own scripts (package.json, a Makefile, a justfile) are tier 2 checks when the body
# is itself a closed-list runner, or a `&&` chain of them, and the script's name carries a check
# verb. The ruling:
# [DEC-29](docs/design-reading-a-session.md#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)  # noqa: E501
# The name rule is there because bodies alone admit `format`-like scripts that only look like
# runners: `"deploy": "pnpm test && ./push.sh"` fails the body rule, and `"clean": "tsc --build
# --clean"` passes it and still must not read as a check.
_SCRIPT_VERBS = frozenset({"test", "tests", "lint", "typecheck", "check", "build"})
_SCRIPT_REFUSED = frozenset(
    {"fix", "format", "write", "deploy", "publish", "release", "install", "clean", "reset", "dev",
     "watch", "serve", "start", "seed", "migrate", "update", "upgrade", "push", "up", "down",
     "open", "preview", "generate", "codegen", "docker"}
)  # fmt: skip
# Words after a package manager that are its own commands, never a script of that name.
_PACKAGE_COMMANDS = frozenset(
    {"install", "i", "add", "remove", "rm", "uninstall", "update", "up", "upgrade", "exec", "dlx",
     "create", "init", "link", "unlink", "list", "ls", "outdated", "publish", "pack", "audit",
     "prune", "store", "env", "config", "fetch", "import", "patch", "rebuild", "rb", "root",
     "setup", "server", "start", "restart", "stop", "test", "t", "x", "why", "info", "pm",
     "workspace", "workspaces", "global", "cache", "run", "run-script", "dev"}
)  # fmt: skip
# Arguments that turn a declared check into something that writes or never ends.
_SCRIPT_WRITING_ARGS = frozenset(
    {"--fix", "--write", "-w", "--update", "-u", "--updateSnapshot", "--update-snapshots",
     "--watch", "--watchAll", "-W", "--fix-only", "--unsafe-fixes"}
)  # fmt: skip
# A declared body that watches, rewrites snapshots or autocorrects is not a check. `-W` is left
# out: `python -W error -m pytest` is a check, and the flag is a warning filter there.
_BODY_WRITING_ARGS = frozenset(
    {"--watch", "--watchAll", "-w", "--continuous", "-u", "--update", "--updateSnapshot",
     "--update-snapshots", "--snapshot-update", "-update", "--autocorrect", "--auto-correct",
     "-a", "-A", "--fix", "--write"}
)  # fmt: skip
_SCRIPT_NAME_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]*")
_MAKE_OPTIONS = re.compile(r"^(?:-s|--silent|--quiet|-k|--keep-going|--no-print-directory|-j\d*)$")
_SCRIPT_DEPTH = 4


def _script_name_ok(name: str, lines: tuple[str, ...] = ()) -> bool:
    tokens = set(re.split(r"[^a-z0-9]+", name.lower()))
    refused = tokens & _SCRIPT_REFUSED
    # `format:check` is the usual spelling of a formatter's verify mode. The name alone is not
    # enough, so the body has to ask for it with `--check` or `-c` on every line.
    if refused == {"format"} and "check" in tokens and lines:
        refused = set() if all(_asks_to_check_only(line) for line in lines) else refused
    return bool(tokens & _SCRIPT_VERBS) and not refused


def _asks_to_check_only(line: str) -> bool:
    return any(word in ("--check", "-c") for word in line.split())


# Package-manager options that run another package's script, another directory's or none: the
# declaration read for this directory is not the one that ran, even when the body is decidable.
_SCRIPT_SELECTING_OPTIONS = re.compile(
    r"^(?:-r|-w|-C|-F|--recursive|--workspaces?|--dir|--cwd|--prefix|--script-shell"
    r"|--ignore-scripts|--filter(?:-prod)?)(?:=|$)"
)


def _package_invocation(
    program: str, rest: list[str], *, deciding: bool = False
) -> tuple[str, list[str]] | None:
    direct = program in ("pnpm", "yarn")
    if rest[:1] in (["run"], ["run-script"]) and len(rest) > 1:
        name, args = rest[1], rest[2:]
    elif direct and rest and rest[0] not in _PACKAGE_COMMANDS:
        name, args = rest[0], rest[1:]
    else:
        return None
    # An option before the literal `--` is the package manager's own, whichever side of the name
    # it sits on: `--prefix`, `--workspace(s)`, `--filter`, `--dir`, `--script-shell` and
    # `--ignore-scripts` each select another package or stop the script, so the declared one is
    # not what ran. After the `--` an argument reaches the script itself.
    own, _separator, forwarded = _partition_double_dash(args)
    if deciding:
        # Asking only which declared body ran: a reporter, a flag or a run option cannot change
        # that, where a selecting option can, and the body's own writing arguments are judged
        # by the runner check, not here.
        if (
            name.startswith("-")
            or _SCRIPT_NAME_RE.fullmatch(name) is None
            or any(_SCRIPT_SELECTING_OPTIONS.match(arg) for arg in own)
        ):
            return None
        return "package", [name]
    if (
        name.startswith("-")
        or _SCRIPT_NAME_RE.fullmatch(name) is None
        or any(arg.startswith("-") for arg in own)
        or any(arg.split("=", 1)[0] in _SCRIPT_WRITING_ARGS for arg in (*own, *forwarded))
        or _defeated_by_arguments(forwarded, "package")
        # The script's body is not read here, and `-e` is ruff's exit-zero switch, so a forwarded
        # bare `-e` is refused rather than guessed at.
        or "-e" in forwarded
    ):
        return None
    return "package", [name]


def _partition_double_dash(args: list[str]) -> tuple[list[str], list[str], list[str]]:
    if "--" not in args:
        return args, [], []
    at = args.index("--")
    return args[:at], ["--"], args[at + 1 :]


# Variables that change which script or recipe a package manager, `make` or `just` runs, or
# whether it runs at all (`npm_config_script_shell=/usr/bin/true`, `MAKEFLAGS=-n`). Each steers
# its own runner and the runners that start other programs, never a direct one: `JUST_ROOT=x
# pytest` still runs pytest. Read in `_family_assignments`.
_MAKE_FLAG_VARIABLES = frozenset({"MAKEFLAGS", "GNUMAKEFLAGS", "MFLAGS"})
_MAKE_INJECTING_VARIABLES = frozenset({"MAKEFILES", "MAKEOVERRIDES", "MAKE"})
# What a make-flag variable may hold and still run the same recipes: a closed list, because the
# variable also takes bare letters (`ni`), `--eval=` and `NAME=value` after `--`, so a list of
# refused flags would miss spellings. `-n -i -q -t -o -W` and anything else refuse.
_HARMLESS_MAKE_FLAG_RE = re.compile(
    r"-?[swk]*(?:j\d*)?|--(?:silent|quiet|keep-going|no-print-directory|print-directory|jobs)"
)
# Programs that start other programs, so can start the runner a variable steers: a package
# manager's script can call `make`, and a recipe can call `npm`. A direct runner is not one.
_RUNNERS_THAT_START_RUNNERS = frozenset({"make", "just", "package", "tox", "nox", "rake"})
_HARMLESS_MAKE_FLAGS = "make-flags"
# Variables that change what any runner finds or whether it runs: a shadowing `PATH`, a script
# shell that exits zero, a startup file (`BASH_ENV`), preloaded code (`NODE_OPTIONS`), or a
# runner's own extra arguments (`PYTEST_ADDOPTS=--collect-only`). Names common words (`ENV`,
# `SHELL`, `PATH`) are also arguments of other commands, so these count only where the shell
# reads them as an assignment, by position.
_ENVIRONMENT_STEERING_RE = re.compile(r"^(?:PATH|NODE_OPTIONS|BASH_ENV|ENV|SHELL)$|_ADDOPTS$")
# Words that may stand between the start of a segment and the assignment they apply.
_ASSIGNING_PREFIX = frozenset({"env", "export", "declare", "typeset", "readonly", "local"})
# A linter's own switch that makes it exit zero whatever it finds, so the body cannot fail.
_EXIT_ZERO_FLAG = "--exit-zero"
_EXIT_CODE_FLAG = "--issues-exit-code"
# Flags that make a closed-list runner run nothing, so its exit status says nothing about the
# code. Keyed by runner because the same spelling is a check's own option elsewhere (`-m` is a
# pytest marker and gradle's dry run, `-n` is xdist's workers and make's dry run, `-x` is pytest's
# stop-at-first-failure and gradle's task exclusion, `-q` is make's question and mvn's quiet).
# `--help` and `--version` are added for every named runner below.
_INFO_FLAGS = frozenset({"--help", "--version"})
_RUN_NOTHING_FLAGS: dict[str, frozenset[str]] = {
    "pytest": frozenset(
        {"--collect-only", "--collectonly", "--co", "--fixtures", "--funcargs",
         "--fixtures-per-test", "--markers", "--setup-plan", "-h", "-V"}
    ),
    # Excluding any task changes what the check is, so `-x` refuses whichever task follows.
    "gradle": frozenset({"--dry-run", "-m", "-x", "--exclude-task", "-h", "-v"}),
    "cargo": frozenset({"--no-run", "--list", "-h", "-V"}),
    "go": frozenset({"-n", "-list"}),
    "make": frozenset(
        {"-n", "--dry-run", "--just-print", "--recon", "-q", "--question", "-t", "--touch", "-h",
         "-v"}
    ),
    # Only the test goal: a package build with its tests skipped still compiles.
    "mvn test": frozenset(
        {"-DskipTests", "-Dmaven.test.skip", "-Dmaven.test.failure.ignore", "-fn", "--fail-never"}
    ),
    "mvn": frozenset({"-h", "-v"}),
    "jest": frozenset({"--listTests", "--showConfig"}),
    "vitest": frozenset({"list"}),
    "mocha": frozenset({"--dry-run", "--list-interfaces", "--list-reporters"}),
    "rspec": frozenset({"--dry-run"}),
    "phpunit": frozenset({"--list-tests", "--list-suites", "--list-groups"}),
    "ctest": frozenset({"-N", "--show-only"}),
    "tox": frozenset({"--notest", "-l", "--listenvs", "-a", "--listenvs-all"}),
    "nox": frozenset({"-l", "--list", "--list-sessions"}),
    "dotnet": frozenset({"--list-tests"}),
    "swift": frozenset({"--list-tests", "-l"}),
    "tsc": frozenset({"--showConfig", "--init"}),
    "eslint": frozenset({"--print-config", "--init"}),
    # A package manager forwards to a script whose body is unread, so only the long flags that
    # name a run-nothing mode in more than one runner count.
    # `--script-shell` swaps the shell npm runs the script with, and `--if-present` exits zero when
    # the script is missing (measured on npm 11, 2026-11-01); `--ignore-scripts` skips only the
    # hooks around a script that is named, so it is not here.
    "package": frozenset(
        {"--collect-only", "--listTests", "--list-tests", "--dry-run", "--no-run",
         "--script-shell", "--if-present"}
    ),
}  # fmt: skip
# Closed-list runners with no flag of their own beyond `--help` and `--version`, so a runner added
# to the list is a conscious choice here. `bundle` resolves to the runner it execs.
_NO_RUN_NOTHING_FLAGS = frozenset(
    {
        "nose2", "unittest", "flake8", "pylint", "stylelint", "golangci-lint", "rubocop",
        "shellcheck", "mypy", "pyright", "test-storybook", "storybook", "deno", "rake", "vite",
        "ruff", "biome", "black", "prettier", "bundle",
    }
)  # fmt: skip
_PACKAGE_MANAGERS = frozenset({"npm", "pnpm", "yarn", "bun"})
_RUNNER_ALIASES = {"py.test": "pytest", "gradlew": "gradle"}
# Pytest options that take a separate value, which may itself start with `--`.
_PYTEST_VALUE_OPTIONS = frozenset(
    {"-k", "-m", "-p", "-c", "-o", "-W", "--deselect", "--ignore", "--ignore-glob", "--rootdir",
     "--junitxml", "--basetemp"}
)  # fmt: skip
_VITEST_SUBCOMMANDS = frozenset({"run", "watch", "dev", "related", "bench", "init"})
# Options that take a value end a cluster of short ones (`-fnothing`, `-j4`, `-kh` is `-k h`).
_MAKE_VALUE_OPTIONS = "CIWfjlo"
_PYTEST_VALUE_LETTERS = "kmrWcpon"


def _runner_key(words: list[str]) -> str:
    """The name `_RUN_NOTHING_FLAGS` keys a runner by: `python -m pytest` and `py.test` are
    pytest, `./gradlew` is gradle, and every package manager is `package`."""
    words = _runner_words(words)
    name = os.path.basename(words[0])
    if _PYTHON_RE.match(words[0]) and words[1:2] == ["-m"] and len(words) > 2:
        name = words[2]
    elif words[:2] == ["bundle", "exec"] and len(words) > 2:
        name = os.path.basename(words[2])
    if name == "mvn" and words[1:2] == ["test"]:
        return "mvn test"
    if name in _PACKAGE_MANAGERS:
        return "package"
    return _RUNNER_ALIASES.get(name, name)


def _cluster_names(word: str, letters: str, value_letters: str) -> bool:
    """Whether a cluster of short options (`-sn`, `-qh`) holds one of `letters` before any letter
    that takes a value."""
    if word.startswith("-") and not word.startswith("--") and word[1:].isalpha():
        for letter in word[1:]:
            if letter in value_letters:
                return False
            if letter in letters:
                return True
    return False


def _manager_steered(
    declared: project_scripts.Declarations | None, words: list[str], raw: tuple[str, ...] = ()
) -> bool:
    """Whether the session changed the script shell of the package manager `words` start with,
    or of npm for a run `npx` started."""
    if declared is None or not words:
        return False
    program = "npm" if _ran_through_npx(raw, words) else os.path.basename(_runner_words(words)[0])
    return program in declared.steered_managers


def _runs_nothing(words: list[str], runner: str | None = None) -> bool:
    """Whether a runner's own arguments make it run nothing (`pytest --collect-only`,
    `cargo test --no-run`, `make test -n`). The runner is named by `runner`, or read from the
    words where they begin with it."""
    if not words:
        return False
    key = runner or _runner_key(words)
    flags = _RUN_NOTHING_FLAGS.get(key)
    if key == "mvn test":
        flags = (flags or frozenset()) | _RUN_NOTHING_FLAGS["mvn"]
    known = flags is not None or key in _NO_RUN_NOTHING_FLAGS
    if not known:
        return False
    flags = (flags or frozenset()) | _INFO_FLAGS
    # After a literal `--` a word is a positional for most runners (`pytest -- --version` names
    # a file). A package manager and cargo forward it, so they read every word.
    scanned = (
        words
        if key in ("package", "cargo")
        else words[: words.index("--")]
        if "--" in words
        else words
    )
    skip = False
    for position, word in enumerate(scanned):
        if skip:
            skip = False
        elif key == "pytest" and word in _PYTEST_VALUE_OPTIONS:
            # The word after a value option is its value (`pytest -k "--co"`), not a flag.
            skip = True
        elif _is_run_nothing_word(key, flags, word, scanned[:position]):
            return True
    return False


def _is_run_nothing_word(key: str, flags: frozenset[str], word: str, earlier: list[str]) -> bool:
    flag, _, value = word.partition("=")
    if value == "false":
        return False
    if flag in flags or (key == "pytest" and _is_collect_prefix(flag)):
        # `list` is vitest's subcommand only before any other (`vitest run list` is a filter).
        return not (
            key == "vitest" and flag == "list" and _VITEST_SUBCOMMANDS.intersection(earlier)
        )
    if key == "make" and _cluster_names(word, "nqthv", _MAKE_VALUE_OPTIONS):
        return True
    if key == "pytest" and _cluster_names(word, "hV", _PYTEST_VALUE_LETTERS):
        return True
    # `-xtest` is `-x test` with the task attached.
    return key == "gradle" and word.startswith("-x") and not word.startswith("--")


def _is_collect_prefix(flag: str) -> bool:
    """`--collect` and longer, which argparse accepts for `--collect-only`."""
    return len(flag) >= len("--coll") and "--collect-only".startswith(flag)


def _exits_zero_by_flag(words: list[str]) -> bool:
    """Whether a command's own arguments make it exit zero (`ruff check --exit-zero`,
    `golangci-lint run --issues-exit-code=0`), which `|| true` and `exit 0` do from outside."""
    # `-e` is ruff's short spelling, and means something else to other tools, so it counts only
    # in a command that names ruff (`uv run ruff check -e .`).
    names_ruff = any(os.path.basename(word) == "ruff" for word in words)
    for index, word in enumerate(words):
        flag, _, value = word.partition("=")
        if flag == _EXIT_ZERO_FLAG or (names_ruff and word == "-e"):
            return True
        if flag == _EXIT_CODE_FLAG:
            given = value if "=" in word else (words[index + 1] if index + 1 < len(words) else "")
            if given == "0":
                return True
    return False


def _defeated_by_arguments(words: list[str], runner: str | None = None) -> bool:
    """Whether a runner's own arguments stop it failing or stop it running, so its exit status
    is no evidence. The one predicate typed, declared and listed commands all meet."""
    return _exits_zero_by_flag(words) or _runs_nothing(words, runner)


# An assignment as the shell reads it, which includes the appending `NAME+=value` that
# `_ASSIGNMENT_RE` (the wrapper stripper's) does not.
_SHELL_ASSIGNMENT_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\+?=")


def _assigns_environment(raw: tuple[str, ...]) -> bool:
    """Whether a segment starts with an assignment of a variable that steers any runner, read
    by position so `echo PATH=x; pytest` is not caught."""
    in_env = False
    skip = False
    for word in raw:
        if skip:
            skip = False
            continue
        assigned = _SHELL_ASSIGNMENT_RE.match(word)
        if assigned:
            if _ENVIRONMENT_STEERING_RE.search(assigned.group(1)):
                return True
            continue
        if os.path.basename(word) == "env":
            in_env = True
        elif in_env and word in ("-u", "--unset"):
            # The name after it is the option's value, not the command `env` runs.
            skip = True
        elif word not in _ASSIGNING_PREFIX and not word.startswith("-"):
            return False
    return False


def _steering_family(name: str, value: str) -> str | None:
    """The family of runners a variable steers, or None for any other variable."""
    upper = name.upper()
    if upper in _MAKE_FLAG_VARIABLES:
        harmless = not set(value) & set("$`=") and all(
            _HARMLESS_MAKE_FLAG_RE.fullmatch(token) for token in value.split()
        )
        return _HARMLESS_MAKE_FLAGS if harmless else "make"
    if upper in _MAKE_INJECTING_VARIABLES:
        return "make"
    for prefix, family in (("NPM_CONFIG_", "package"), ("YARN_", "yarn"), ("JUST_", "just")):
        if upper.startswith(prefix):
            return family
    return None


def _assigned_family(word: str) -> str | None:
    assigned = _SHELL_ASSIGNMENT_RE.match(word)
    return _steering_family(assigned.group(1), word.split("=", 1)[1]) if assigned else None


def _family_assignments(raw: tuple[str, ...]) -> tuple[frozenset[str], bool]:
    """The steering families a segment assigns, and whether they outlast it.

    An assignment before the program (`MAKEFLAGS=-n make test`, `env JUST_ROOT=x just test`) steers
    its own segment only; an assignment-only segment or an `export` steers every later one. A word
    after the program is an assignment only to `make`, whose command line takes them."""
    in_env = skip = False
    program_at = len(raw)
    for index, word in enumerate(raw):
        if skip:
            skip = False
        elif _SHELL_ASSIGNMENT_RE.match(word):
            continue
        elif os.path.basename(word) == "env":
            in_env = True
        elif in_env and word in ("-u", "--unset"):
            skip = True
        elif word in _ASSIGNING_PREFIX:
            continue
        elif not (word.startswith("-") or os.path.basename(word) in command_reads.LAUNCH_WRAPPERS):
            program_at = index
            break
    scanned = raw[:program_at]
    if raw[program_at : program_at + 1] and os.path.basename(raw[program_at]) == "make":
        scanned = raw
    found = {family for word in scanned if (family := _assigned_family(word))}
    return frozenset(found), program_at == len(raw) and not in_env


def _segment_steering(parts: list[_Part]) -> list[frozenset[str]]:
    """The steering families that reach each segment: its own and every earlier persisting one."""
    inherited: frozenset[str] = frozenset()
    reaching = []
    for part in parts:
        own, persists = _family_assignments(part.raw)
        reaching.append(inherited | own)
        if persists:
            inherited |= own
    return reaching


def _ran_through_npx(raw: tuple[str, ...], words: list[str]) -> bool:
    """Whether `npx` stood before the runner in the segment, which the wrapper stripper has
    removed from `words`. `npx foo` is `npm exec foo`, so npm's own settings decide whether it
    runs (measured on npm 11, 2026-11-01), unlike `pnpm exec` and `bunx`, which still run it."""
    return any(os.path.basename(word) == "npx" for word in raw[: max(0, len(raw) - len(words))])


def _family_reaches(
    families: frozenset[str], words: list[str] | None, raw: tuple[str, ...] = ()
) -> bool:
    """Whether a steering family reaches the runner `words` start with. With no words, whether any
    family could reach some runner."""
    if words is None:
        return bool(families - {_HARMLESS_MAKE_FLAGS})
    if words and _ran_through_npx(raw, words):
        return "package" in families
    if not families or not words or _runner_key(words) not in _RUNNERS_THAT_START_RUNNERS:
        return False
    # A harmless make flag changes nothing for make itself, but a package manager's script
    # could call make under it with the value read by a recipe nobody read.
    return bool(families - {_HARMLESS_MAKE_FLAGS}) or _runner_key(words) != "make"


def _steers_a_script(
    raw: tuple[str, ...],
    words: list[str] | None = None,
    steering: frozenset[str] | None = None,
) -> bool:
    """Whether a segment's words, before stripping, assign a variable that steers the run `words`
    start. `steering` is what reaches the segment, where an earlier export adds to its own."""
    families = _family_assignments(raw)[0] if steering is None else steering
    return _assigns_environment(raw) or _family_reaches(families, words, raw)


def _script_invocation(words: list[str], *, deciding: bool = False) -> tuple[str, list[str]] | None:
    """The declaring-file kind and script names a command runs, or None for anything else.

    Only the plain forms: no package-manager option on either side of the script's name before a
    literal `--` (`--filter`, `-r`, `-C`, `--dir`, `--prefix` and `--workspace` select another
    package or directory, whose declarations are not read, and `--script-shell` can stop the script
    running), and no argument that writes.
    """
    if not words:
        return None
    program, rest = words[0], words[1:]
    if program in ("npm", "pnpm", "yarn", "bun"):
        return _package_invocation(program, rest, deciding=deciding)
    if program == "make":
        rest = [word for word in rest if not _MAKE_OPTIONS.match(word)]
    elif program != "just":
        return None
    if not rest or any(_SCRIPT_NAME_RE.fullmatch(word) is None for word in rest):
        return None
    return program, rest


def _script_line_is_check(
    declared: project_scripts.Declarations, line: str, depth: int, trail: tuple[str, ...]
) -> bool:
    """Whether one declared command line is a `&&` chain of closed-list runners and checks."""
    try:
        parts = _call_parts(line)
    except _Unbalanced:
        return False
    steering = _segment_steering(parts)
    for index, part in enumerate(parts):
        words = part.words
        if (
            part.over_limit
            or not words
            or part.hides_change
            or part.background
            or part.opens
            or part.closes
            or part.syntax
            or shell_lexer._writes_a_file(part.redirects)  # noqa: SLF001
            or (index < len(parts) - 1 and part.joiner != "&&")
            or _is_fixer(words)
            or _always_zero(words)
            or _defeated_by_arguments(words)
            or _assigns_environment(part.assignments)
            or _steers_a_script(part.raw, words, steering[index])
            or _manager_steered(declared, words, part.raw)
            or any(word.split("=", 1)[0] in _BODY_WRITING_ARGS for word in words)
        ):
            return False
        if _is_check(words):
            continue
        invoked = _script_invocation(words)
        if invoked is None or depth >= _SCRIPT_DEPTH:
            return False
        kind, names = invoked
        if not all(_script_is_check(declared, kind, name, depth + 1, trail) for name in names):
            return False
    return bool(parts)


def _script_is_check(
    declared: project_scripts.Declarations,
    kind: str,
    name: str,
    depth: int = 0,
    trail: tuple[str, ...] = (),
    *,
    named: bool = True,
) -> bool:
    key = (kind, name, named)
    if key in declared.memo:
        return declared.memo[key]
    top = not trail
    identity = f"{kind}:{name}"
    script = declared.kind(kind).get(name)
    result = False
    if (
        script is not None
        and not script.withdrawn
        and identity not in trail
        and (not named or _script_name_ok(name, script.lines))
    ):
        trail = (*trail, identity)
        result = (
            bool(script.lines or script.needs)
            and all(
                _script_is_check(declared, kind, need, depth + 1, trail) for need in script.needs
            )
            and all(_script_line_is_check(declared, line, depth, trail) for line in script.lines)
            # `npm` and `pnpm` run `pre<name>` and `post<name>` around a script, so a hook that is
            # not itself a check makes the script something else.
            and (
                kind != "package"
                or all(
                    hook not in declared.package
                    or _script_is_check(declared, kind, hook, depth + 1, trail, named=False)
                    for hook in (f"pre{name}", f"post{name}")
                )
            )
        )
    # Only an answer reached from the top is kept: one reached under a cycle guard or the depth
    # limit is a fact about that path, and would poison a later direct ask.
    if top:
        declared.memo[key] = result
    return result


def _declared_check(
    declared: project_scripts.Declarations | None,
    directory: str,
    words: list[str],
    raw: tuple[str, ...] = (),
    steering: frozenset[str] | None = None,
) -> bool:
    """Whether a segment runs a script the project's own declarations make a check.

    Only in the toplevel of the work tree the declarations were read from: a command in a
    subfolder runs that folder's own scripts, which are not read.
    """
    if (
        declared is None
        or not words
        or not declared.at(directory)
        or _steers_a_script(raw, words, steering)
        or _manager_steered(declared, words, raw)
    ):
        return False
    invoked = _script_invocation(words)
    if invoked is None:
        return False
    kind, names = invoked
    return all(_script_is_check(declared, kind, name) for name in names)


# Every bash and zsh builtin: a listed one runs in the shell and tests nothing of the project's.
# The whole set rather than a hand-picked subset, because an owner ruling names the class and a
# missing name (`shopt`, `exec`, `exit 1`) counted as a check. `echo`, `true`, `:` and `printf` are
# refused first, as cannot-fail commands with their own reason.
_LISTED_BUILTINS = frozenset(
    {"alias", "bg", "bind", "break", "builtin", "caller", "cd", "command", "compgen", "complete",
     "compopt", "continue", "coproc", "declare", "dirs", "disown", "echo", "enable", "eval", "exec",
     "exit", "export", "false", "fc", "fg", "getopts", "hash", "help", "history", "jobs", "kill",
     "let", "local", "logout", "mapfile", "popd", "printf", "pushd", "pwd", "read", "readarray",
     "readonly", "return", "set", "shift", "shopt", "source", "suspend", "test", "times", "trap",
     "true", "type", "typeset", "ulimit", "umask", "unalias", "unset", "wait", "[", "[[", ".", ":"}
)  # fmt: skip


def _listed_part(entry: str) -> _Part | None:
    """The words of one command a reader listed, as a session's segment would carry them, or none
    where it is not one plain command."""
    try:
        parts = _call_parts(entry)
    except Exception:  # noqa: BLE001 - any parser fault is an entry that does not count
        return None
    if len(parts) != 1:
        return None
    part = parts[0]
    if (
        not part.words
        or part.hides_change
        or part.background
        or part.opens
        or part.closes
        or part.syntax
        or part.redirects
        or part.joiner
    ):
        return None
    return part


def _listed_words(entry: str) -> tuple[str, ...]:
    part = _listed_part(entry)
    return tuple(part.words) if part and not part.over_limit else ()


def listed_entry_refusal(entry: str) -> tuple[str, str]:
    """Why a command a reader listed can never count as a check, and the program it names.

    The reason is empty where it can. Whatever cannot fail or only reads never passes, whatever
    its tier
    ([DEC-29](docs/design-reading-a-session.md#dec-29-a-commands-result-is-evidence-by-tier-and-a-command-that-cannot-fail-never-passes)),
    and a listed command is held to the same rules as a declared script's body: one plain command,
    no redirect, no fixer.
    """
    part = _listed_part(entry)
    if not part:
        return reader_checks.NOT_ONE_COMMAND_REASON, reader_checks.program_of(entry.split(None, 16))
    if part.over_limit:
        return reader_checks.WRAPPER_LIMIT_REASON, reader_checks.program_of(entry.split(None, 16))
    program = reader_checks.program_of(part.words)
    # The first walk already counted the entire chain. Strip the retained
    # listing suffix only to judge the program at its end.
    command = command_reads.strip_wrappers(part.words, shorthand=_is_pnpm_shorthand, listed=True)
    if not command.words or command.appends_args:
        return reader_checks.NOT_ONE_COMMAND_REASON, program
    return _listed_program_refusal(command.words, part.raw), program


def _listed_program_refusal(listed: list[str], raw: tuple[str, ...]) -> str:
    reason = ""
    if _always_zero(listed) or _exits_zero_by_flag(listed):
        reason = reader_checks.CANNOT_FAIL_REASON
    elif _runs_nothing(listed):
        reason = reader_checks.RUNS_NOTHING_REASON
    elif os.path.basename(listed[0]) in _LISTED_BUILTINS or (
        raw and os.path.basename(raw[0]) in _LISTED_BUILTINS
    ):
        reason = reader_checks.BUILTIN_REASON
    elif command_reads.uncertain_listing(listed):
        reason = reader_checks.UNKNOWN_OPTION_REASON
    elif shell_lexer._reads_only([], listed, check=True):  # noqa: SLF001
        reason = (
            reader_checks.SED_PRINT_REASON
            if os.path.basename(listed[0]) == "sed" and not shell_lexer._reads_only([], listed)  # noqa: SLF001
            else reader_checks.READ_ONLY_REASON
        )
    elif _is_fixer(listed) or any(w.split("=", 1)[0] in _BODY_WRITING_ARGS for w in listed):
        reason = reader_checks.WRITES_REASON
    return reason


def _listed_check(
    declared: project_scripts.Declarations | None,
    words: list[str],
    raw: tuple[str, ...],
    directory: str,
    steering: frozenset[str] | None = None,
) -> bool:
    """Whether a segment is exactly a command the reader listed for this project.

    `directory` is where the segment ran, or empty where that cannot be placed.

    A program on the PATH, or by an absolute path, counts from any folder. A relative path
    (`./check.sh`) is a file of the project, so it counts only where it ran from the project's
    root, and never when the session wrote that file: the agent could have written the script it
    then ran.
    """
    if (
        declared is None
        or not declared.listed
        or _steers_a_script(raw, words, steering)
        or _manager_steered(declared, words, raw)
        or tuple(words) not in declared.listed
    ):
        return False
    program = words[0]
    if "/" not in program:
        return True
    if os.path.basename(program) in declared.listing_writes:
        return False
    return os.path.isabs(program) or declared.at_listed_root(directory)


_always_zero = command_reads.always_zero


def _is_fixer(words: list[str]) -> bool:
    """A formatter or fixer run: a change that ages every pass (verifier,
    2026-09-24), whether or not it is also a check."""
    if not words:
        return False
    words = _runner_words(words)
    flags = {word.split("=", 1)[0] for word in words[1:]}
    if _FIX_FLAGS & flags:
        return True
    if flags & _RUNNER_FIX_FLAGS.get(words[0], frozenset()) and (
        words[0] != "storybook" or words[1:2] == ["test"]
    ):
        return True
    if (
        words[:2] in (["pnpm", "test:stories"], ["yarn", "test:stories"])
        or words[:3]
        in (
            ["npm", "run", "test:stories"],
            ["pnpm", "run", "test:stories"],
            ["yarn", "run", "test:stories"],
        )
    ) and flags & _RUNNER_FIX_FLAGS["storybook"]:
        return True
    if words[0] == "black" or words[:2] == ["ruff", "format"]:
        return "--check" not in flags
    return words[0] == "prettier" and "-w" in flags
