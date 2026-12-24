"""Which shell commands only read, and the small word tables a reading of a command needs."""

from __future__ import annotations

import os
import re
import shlex
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from .redaction import programs
from .redaction.programs import _LISTED_WRAPPERS, _RUNNER_VALUE_OPTIONS

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping


# Commands whose own exit status is always 0, or whose result is not the command's own: a pass of
# one proves nothing. `export`, `unset` and `set` only change the shell, `eval` runs text this
# reading cannot see, and `tee` exits 0 whatever the program feeding it did.
ALWAYS_ZERO_WORDS: Final = frozenset(
    {"true", ":", "printf", "echo", "export", "unset", "set", "eval", "tee"}
)
LAUNCH_WRAPPERS: Final = frozenset({"command", "builtin", "nohup", "exec", "time"})
_DIGITS: Final = re.compile(r"[0-9]+")


ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_WRAPPER_PAIRS = (["uv", "run"], ["poetry", "run"], ["pipenv", "run"], ["pnpm", "exec"])


def _after_launcher(words: list[str], at: int) -> int:
    while at < len(words) and words[at] == "-p":
        at += 1
    return at + 1 if at < len(words) and words[at] == "--" else at


MAX_COMMAND_WRAPPERS: Final = 3


class StrippedCommand(NamedTuple):
    words: list[str]
    filtered: bool
    depth: int
    overflow_start: int = 0
    assignments: tuple[str, ...] = ()
    appends_args: bool = False

    @property
    def incomplete(self) -> bool:
        # xargs can append options from stdin, including git log --output.
        return self.over_limit or self.appends_args

    @property
    def over_limit(self) -> bool:
        return self.depth > MAX_COMMAND_WRAPPERS


def strip_wrappers(
    words: list[str],
    *,
    shorthand: Callable[[list[str]], bool] | None = None,
    listed: bool = False,
) -> StrippedCommand:
    """On overflow retain only the masking boundary. No suffix can prove a read."""
    original = words
    depth = 0
    match_suffix: StrippedCommand | None = None
    assignments: list[str] = []
    rtk = False
    appends_args = False
    while words:
        at = 0
        while at < len(words) and ASSIGNMENT_RE.match(words[at]):
            assignments.append(words[at])
            at += 1
        if at:
            words = words[at:]
            continue
        program = os.path.basename(words[0])
        if program == "rtk":
            # Proxy and its newer name bypass preserve the runner's output and status.
            proxied = words[1:2] in (["proxy"], ["bypass"])
            words, rtk = unwrap_rtk(words), rtk or not proxied
        elif program in LAUNCH_WRAPPERS:
            words = words[_after_launcher(words, 1) :]
        elif program in _LISTED_WRAPPERS:
            appends_args |= program == "xargs"
            # Count every launcher, but keep the exact listed suffix for matching.
            if not listed and match_suffix is None:
                match_suffix = StrippedCommand(words, rtk, depth, assignments=tuple(assignments))
            words = words[programs._after_options(words, 1, _LISTED_WRAPPERS[program]) :]  # noqa: SLF001
        elif [program, *words[1:2]] in _WRAPPER_PAIRS:
            words = words[
                programs._after_options(  # noqa: SLF001
                    words, 2, _RUNNER_VALUE_OPTIONS.get(program, frozenset())
                ) :
            ]
        elif program in ("npx", "bunx"):
            words = words[programs._after_options(words, 1, _RUNNER_VALUE_OPTIONS[program]) :]  # noqa: SLF001
        elif shorthand and shorthand(words):
            words = words[1:]
        elif program == "env":
            command = _env_command(words[1:], assignments)
            if command is None:
                break
            words = command
        elif program == "timeout":
            words = words[programs._after_timeout(words, 1) :]  # noqa: SLF001
        else:
            break
        depth += 1
        if depth > MAX_COMMAND_WRAPPERS:
            return StrippedCommand([], rtk, depth, len(original) - len(words))
    if match_suffix:
        return match_suffix._replace(appends_args=appends_args)
    return StrippedCommand(
        words, rtk, depth, assignments=tuple(assignments), appends_args=appends_args
    )


def _env_command(words: list[str], assignments: list[str]) -> list[str] | None:
    """The command `env` runs, past assignments, `-i`, `-u NAME` and `--`; None
    for any other option. `-S` re-splits a string and `-C` changes directory,
    so neither is a wrapper (owner, 2026-09-25)."""
    at = 0
    while at < len(words):
        word = words[at]
        at += 1
        if ASSIGNMENT_RE.match(word):
            assignments.append(word)
        elif word in ("-u", "--unset"):
            at += 1
        elif word in ("-i", "--ignore-environment", "-") or word.startswith(("--unset=", "-u")):
            continue
        elif word == "--":
            return words[at:] or None
        elif word.startswith("-"):
            return None
        else:
            return words[at - 1 :]
    return None


def unwrap_rtk(words: list[str]) -> list[str]:
    """RTK names file readers and eslint differently. Proxy and bypass take literal commands."""
    if words[1:2] in (["proxy"], ["bypass"]):
        return words[2:]
    if words[1:2] == ["read"]:
        args = words[2:]
        verb = "head" if "--head-lines" in args else "tail" if "--tail-lines" in args else "cat"
        return [verb, *args]
    return ["eslint", *words[2:]] if words[1:2] == ["lint"] else words[1:]


READ_ONLY_WORDS = frozenset(
    {"ls", "cat", "head", "tail", "grep", "rg", "find", "wc", "pwd", "echo", "which", "file",
     "stat", "tree", "less"}
)  # fmt: skip
READ_ONLY_PAIRS = frozenset(
    {
        "git status",
        "git log",
        "git diff",
        "git show",
        "git rev-parse",
        "git merge-base",
        "git fetch",
    }
)
# Owner, 2026-10-27: waiting on CI is not a change. These only read a pull request, a run or a
# pipeline, so a polling loop stops ageing the passes before it. The ruling:
# [DEC-23](docs/design-reading-a-session.md#amended-2026-10-27-owner-ci-polling-commands-are-read-only)  # noqa: E501
# `gh run download` and `gh pr checkout` write files and are deliberately absent; a `--log`
# sent to a file is a redirect, which `_reads_only` already refuses.
READ_ONLY_TRIPLES = frozenset(
    {
        "gh issue view",
        "gh issue list",
        "gh label list",
        "gh project view",
        "gh project item-list",
        "gh project field-list",
        "gh auth status",
        "gh pr diff",
        "gh pr checks",
        "gh pr view",
        "gh run view",
        "gh run list",
        "gh run watch",
        "glab ci status",
        "glab mr view",
        "glab ci list",
        "glab ci get",
        "glab ci trace",
    }
)
# Options that make a read-only command write or run something, per command:
# `find -o` is an OR and stays read-only, `tree -o` writes a file.
_WRITING_OPTIONS = {
    "find": frozenset(
        {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"}
    ),
    "tree": frozenset({"-o"}),
    # `less -o FILE` and `-O FILE` write a log of what it reads; the attached `-oFILE` form is
    # caught by `_reads_only`, which sees no `=` to split on.
    "less": frozenset({"-o", "-O", "--log-file", "--LOG-FILE"}),
    "git diff": frozenset({"--output"}),
    "git log": frozenset({"--output"}),
    "git show": frozenset({"--output"}),
}
# `-o FILE` may sit at the end of a flag cluster (`-So FILE`).
_LESS_LOG_RE = re.compile(r"-[A-Za-z]*[oO]|--log-file", re.IGNORECASE)


def gh_api_reads_only(args: list[str]) -> bool:
    """A REST GET without body/field flags, headers, caching or unknown options.

    gh changes its default method to POST when fields are supplied. Cache
    writes locally; a header may override the HTTP method at the endpoint.
    """
    value_options = {"-X", "--method", "-q", "--jq", "-t", "--template", "--hostname"}
    boolean_options = {
        "--paginate",
        "--slurp",
        "--silent",
        "--include",
        "-i",
        "--verbose",
        "--allow-escape-sequences",
    }
    endpoints: list[str] = []
    index = 0
    while index < len(args):
        word = args[index]
        index += 1
        option, sep, value = word.partition("=")
        if not sep and word[:2] in {"-X", "-q", "-t"} and len(word) > 2:
            option, value = word[:2], word[2:]
        if option in value_options:
            if not value:
                if index == len(args):
                    return False
                value = args[index]
                index += 1
            if option in {"-X", "--method"} and value != "GET":
                return False
        elif word in boolean_options:
            continue
        elif word.startswith("-"):
            return False
        else:
            endpoints.append(word)
    return len(endpoints) == 1 and endpoints[0].lstrip("/") != "graphql"


class ExpandedWord(str):
    """Decoded shell text whose runtime value may differ, even after wrapper removal."""

    __slots__ = ()


def _sed_program_acts(program: str) -> bool:
    """Admit only complete, write-free commands. Never rescan an unterminated field."""
    i, n = 0, len(program)

    def field(delimiter: str, *, pattern: bool) -> bool:
        nonlocal i
        while i < n:
            char = program[i]
            i += 1
            if char == delimiter:
                return True
            if char == "\n" or (pattern and char == "["):
                return False
            if char == "\\":
                if i == n or program[i] == "\n":
                    return False
                i += 1
        return False

    def spaces() -> None:
        nonlocal i
        while i < n and program[i] in " \t":
            i += 1

    def address() -> bool:
        nonlocal i
        if i < n and program[i] in "$/":
            i += 1
            return program[i - 1] == "$" or field("/", pattern=True)
        start = i
        while i < n and program[i] in "0123456789":
            i += 1
        return i > start

    seen = False
    while i < n:
        if program[i] in " \t\n;":
            i += 1
            continue
        if program[i] in "$/0123456789":
            if not address():
                return True
            spaces()
            if i < n and program[i] == ",":
                i += 1
                spaces()
                if not address():
                    return True
                spaces()
        if i == n:
            return True
        command = program[i]
        i += 1
        if command == "s":
            if i == n or program[i] not in "/#|:@%":
                return True
            delimiter = program[i]
            i += 1
            if not field(delimiter, pattern=True) or not field(delimiter, pattern=False):
                return True
            while i < n and program[i] in "gpIi":
                i += 1
        elif command not in "pPdDnNhHgGxq=":
            return True
        seen = True
        spaces()
        if i < n and program[i] not in ";\n":
            return True
    return not seen


def sed_is_view(args: list[str], *, require_n: bool = False) -> bool:
    return _sed_view(args, require_n=require_n) is True


def _sed_view(args: list[str], *, require_n: bool) -> bool | None:
    """Only literal programs can rule out a write. An attached -e ends a flag cluster."""
    if any(isinstance(arg, ExpandedWord) for arg in args):
        return False
    programs: list[str] = []
    expect_program = quiet = False
    for index, arg in enumerate(args):
        if expect_program:
            programs.append(arg)
            expect_program = False
        elif arg == "--":
            if not programs:
                programs.extend(args[index + 1 : index + 2])
            break
        elif arg.startswith("--"):
            if arg in {"--quiet", "--silent"}:
                quiet = True
            elif arg == "--expression":
                expect_program = True
            elif arg.startswith("--expression="):
                programs.append(arg.partition("=")[2])
            elif arg not in {
                "--regexp-extended",
                "--posix",
                "--sandbox",
                "--unbuffered",
                "--separate",
                "--null-data",
                "--binary",
                "--debug",
            }:
                return False if arg.partition("=")[0] == "--in-place" else None
        elif arg.startswith("-") and len(arg) > 1:
            flags, expression, tail = arg[1:].partition("e")
            if set(flags) - set("nErsuzb"):
                return False if "i" in flags else None
            quiet |= "n" in flags
            if expression and tail:
                programs.append(tail)
            elif expression:
                expect_program = True
        elif not programs:
            programs.append(arg)
    return (
        (quiet or not require_n)
        and bool(programs)
        and not expect_program
        and not any(
            _sed_program_acts(program)
            for program in programs
            if not (program.lstrip(" \t").startswith("#") and "\n" not in program)
        )
    )


def _branch_listing(args: list[str]) -> bool | None:
    # A name on its own creates a branch. Listing and commit filters accept patterns,
    # but Git can still parse a later option as a request to rename or delete.
    patterns = False
    options = {
        "--all",
        "--remotes",
        "--verbose",
        "--show-current",
        "--no-color",
        "--color",
        "--no-column",
        "--column",
        "--ignore-case",
        "--no-abbrev",
        "--column=always",
    }
    filters = {"--contains", "--no-contains", "--merged", "--no-merged", "--points-at"}
    valued = filters | {"--format", "--sort", "--color"}
    rest = iter(args)
    for word in rest:
        if word == "--":
            return patterns or next(rest, None) is None
        if word == "--list":
            patterns = True
        elif re.fullmatch(r"-[iarvql]+", word):
            patterns |= "l" in word
        elif word in options or re.fullmatch(r"--abbrev=[0-9]+", word):
            continue
        elif word in {"--sort", "--format", "--points-at"}:
            if not next(rest, None):
                return False
            patterns |= word == "--points-at"
        elif word in filters:
            patterns = True
        elif "=" in word and word.partition("=")[0] in valued:
            patterns |= word.partition("=")[0] in filters
        elif word.startswith("-"):
            if re.fullmatch(
                r"-(?:[dDmMcCf]+|[iarvql]*[dD][iarvqldDf]*|u.*)", word
            ) or word.partition("=")[0] in {
                "--delete",
                "--move",
                "--copy",
                "--force",
                "--set-upstream-to",
                "--edit-description",
                "--unset-upstream",
            }:
                return False
            return None
        elif not patterns:
            return False
    return True


_GIT_VALUE_OPTIONS = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix"}
)
_GIT_FLAGS = frozenset(
    {
        "--no-pager",
        "-P",
        "--paginate",
        "-p",
        "--bare",
        "--no-replace-objects",
        "--no-optional-locks",
        "--literal-pathspecs",
        "--glob-pathspecs",
        "--noglob-pathspecs",
        "--icase-pathspecs",
        "--no-lazy-fetch",
    }
)


def lookup_words(words: list[str]) -> list[str]:
    """Normalize only for read decisions. Exact paths still identify listed checks."""
    if os.path.basename(words[0]) in _LISTED_WRAPPERS:
        command = strip_wrappers(words, listed=True)
        if command.incomplete:
            return words
        words = command.words or words
    program = os.path.basename(words[0]) or words[0]
    at = 1
    if program == "git":
        while at < len(words):
            option = words[at]
            if option in _GIT_VALUE_OPTIONS:
                at += 2
            elif (
                option in _GIT_FLAGS
                or option.startswith(("-C", "-c", "--exec-path="))
                or option.partition("=")[0] in _GIT_VALUE_OPTIONS
            ):
                at += 1
            else:
                break
    return words if at == 1 and program == words[0] else [program, *words[at:]]


def uncertain_listing(words: list[str]) -> bool:
    """An unrecognized listing option can age a pass without proving a change."""
    words = lookup_words(words)
    if words[:2] == ["git", "branch"]:
        return _branch_listing(words[2:]) is None
    return words[:1] == ["sed"] and _sed_view(words[1:], require_n=True) is None


def read_only_command(words: list[str], *, check: bool = False) -> bool:
    """Shared by parsed segments and stored command summaries, before shell redirects."""
    words = lookup_words(words)
    if words[0] == "sed":
        # A literal print without -n cannot prove a check either. Only quiet
        # views belong to the narrower list that keeps an earlier pass fresh.
        return sed_is_view(words[1:], require_n=not check)
    if words[:2] == ["git", "branch"]:
        return _branch_listing(words[2:]) is True
    if words[0] == "date":
        # Both GNU and BSD accept a positional clock-setting operand. Keep
        # the portable display forms closed rather than just excluding -s.
        args = [w for w in words[1:] if w not in {"-u", "--utc", "--universal"}]
        return not args or (len(args) == 1 and args[0].startswith("+"))
    if words[:2] == ["gh", "api"]:
        return gh_api_reads_only(words[2:])
    writing = _WRITING_OPTIONS.get(words[0]) or _WRITING_OPTIONS.get(" ".join(words[:2]))
    if (writing and writing & {w.split("=", 1)[0] for w in words[1:]}) or (
        words[0] == "less" and any(_LESS_LOG_RE.match(w) for w in words[1:])
    ):
        return False
    return (
        " ".join(words[:3]) in READ_ONLY_TRIPLES
        or " ".join(words[:2]) in READ_ONLY_PAIRS
        or words[0] in READ_ONLY_WORDS
        or words[0] == "jq"
    )


# Loop controls with no ordinary command result. In particular, `false` can report a failure.
_NEVER_FAILS_WORDS = frozenset({"sleep", "seq", "test", "[", "[["})


def summary_command(line: str) -> StrippedCommand:
    try:
        words = shlex.split(line)
    except ValueError:
        words = line.split()
    return strip_wrappers(words, listed=True)


def summary_words(line: str) -> list[str]:
    command = summary_command(line)
    if command.incomplete or not command.words:
        return []
    head, *args = command.words
    return [os.path.basename(head) or head, *args]


def excluded_lookup(words: list[str]) -> bool:
    """Nonquiet prints and uncertain options can age a pass but never earn one."""
    return read_only_command(words, check=True) or uncertain_listing(words)


def read_only_report(entry: Mapping[str, Any], line: str | None = None) -> bool:
    """Older collectors marked successful reads as ordinary commands that could fail."""
    if entry.get("subject") not in ("command", "check"):
        return False
    if entry.get("output_redirected") is True and entry.get("cannot_fail") is False:
        return False
    words = summary_words(str(entry.get("summary") or "") if line is None else line)
    if words[:1] == ["sed"] and entry.get("multiline_sed_write") is True:
        return False
    return bool(words) and (excluded_lookup(words) or words[0] in _NEVER_FAILS_WORDS)


def launched_words(words: list[str]) -> list[str]:
    """The words of the program a segment launches: past `command`, `nohup`, `time` and their
    `-p`, with a path (`/bin/true`) reduced to its program name."""
    at = 0
    while at < len(words) and os.path.basename(words[at]) in LAUNCH_WRAPPERS:
        at = _after_launcher(words, at + 1)
    rest = words[at:]
    return [os.path.basename(rest[0]) or rest[0], *rest[1:]] if rest else rest


def always_zero(words: list[str]) -> bool:
    """Whether a segment's exit status is 0 whatever it does, by any spelling of it."""
    rest = launched_words(words)
    if not rest:
        return False
    if rest[0] in ALWAYS_ZERO_WORDS:
        return True
    return rest[0] in {"exit", "return"} and (
        len(rest) == 1 or (_DIGITS.fullmatch(rest[1]) is not None and not rest[1].strip("0"))
    )


# Programs that run a script handed to them on the command line, with the flag that carries it.
# The script is code the reader wrote or the model did, and a literal credential inside it has no
# shape a mask could find, so a line that lists the command shows it as one opaque word.
_INLINE_SCRIPT_FLAG: Final = {
    "python": re.compile(r"^-[A-Za-z]*c$"),
    "node": re.compile(r"^(?:-[ep]|--eval|--print|-pe)$"),
    "ruby": re.compile(r"^-[A-Za-z0-9]*e$"),
    "perl": re.compile(r"^-[A-Za-z0-9]*[eE]$"),
    "bun": re.compile(r"^(?:-[ep]|--eval|--print)$"),
    "php": re.compile(r"^-r$"),
    "deno": re.compile(r"^$"),
}
# `python -c"..."`, `node --eval=...`: the script joined to its flag.
_INLINE_SCRIPT_JOINED: Final = {
    "python": re.compile(r"^(-c).+$", re.DOTALL),
    "node": re.compile(r"^(--eval=|--print=).+$", re.DOTALL),
    "ruby": re.compile(r"^(-e).+$", re.DOTALL),
    "perl": re.compile(r"^(-[eE]).+$", re.DOTALL),
    "bun": re.compile(r"^(--eval=|--print=).+$", re.DOTALL),
    "php": re.compile(r"^(-r).+$", re.DOTALL),
    "deno": re.compile(r"^$"),
}
# Flags that take a word of their own, so it is not read as the script file. One table per
# interpreter, because `-I` and `-i` take no value in python, node or perl and one shared set let
# them swallow the `-c` after them and print the script whole. An unknown flag takes no value, so
# the word after it is met next; a word counts as the script file only when it looks like one
# (`_looks_like_script_file`), and anything else keeps the scan going toward the script flag.
_INLINE_VALUE_FLAGS: Final = {
    "python": frozenset({"-W", "-X"}),
    "node": frozenset(
        {"-r", "--require", "--import", "--loader", "--experimental-loader", "--env-file",
         "--max-old-space-size", "--conditions", "-C", "--stack-size"}
    ),
    "ruby": frozenset({"-r", "-I", "-C"}),
    "perl": frozenset({"-I", "-M", "-m"}),
    "bun": frozenset({"-r", "--preload", "--import", "--env-file", "--cwd", "-c", "--config"}),
    "php": frozenset({"-c", "-d", "-z"}),
    "deno": frozenset({"--ext", "--env", "--env-file", "--import-map", "--config", "-c"}),
}  # fmt: skip
_INLINE_PROGRAMS: Final = re.compile(
    r"^(?:(?P<python>(?:python|pypy)(?:\d+(?:\.\d+)?)?)|(?P<node>node|nodejs)|(?P<ruby>ruby)"
    r"|(?P<perl>perl)|(?P<bun>bun)|(?P<php>php\d*(?:\.\d+)?)|(?P<deno>deno))$"
)


_SCRIPT_FILE: Final = re.compile(r"[/\\]|\.(?:py|pyw|js|mjs|cjs|rb|pl|pm|ts)$")


def _looks_like_script_file(word: str) -> bool:
    return _SCRIPT_FILE.search(word) is not None


def _inline_start(words: list[str]) -> tuple[int, str]:
    """The first word that names a script interpreter, with its kind, or (-1, "").

    Scanned rather than read from `_program`, so `docker exec c python3 -c ...`, `timeout 10
    python3 ...` and `uv run --python 3.12 python -c ...` are found behind their wrappers. A
    word that only looks like one (`echo python`) hides a following flag's value on a tier 3
    line, which is the safe side to err on.
    """
    for at, word in enumerate(words):
        match = _INLINE_PROGRAMS.match(os.path.basename(word))
        if match is not None:
            return at, match.lastgroup or ""
    return -1, ""


def inline_script_words(words: list[str]) -> dict[int, str]:
    """The words that are a script given on the command line, by index, each with the text
    of its own flag that stays visible (`-c`, `--eval=`, or empty for a separate word).

    Read only before the script file or `-m` module, so `python -m pytest -c conf.ini` and
    `node deploy.js -e prod` name a script's own flags and are left alone.
    """
    start, kind = _inline_start(words)
    if not kind:
        return {}
    value_flags = _INLINE_VALUE_FLAGS[kind]
    if kind == "deno":
        return _deno_eval_script(words, start, value_flags)
    found: dict[int, str] = {}
    index = start + 1
    while index < len(words):
        word = words[index]
        if word == "--" or (kind == "python" and word == "-m"):
            break
        if not word.startswith("-"):
            # A path-like word right after an unlisted flag is taken as that flag's value
            # (`node --diagnostic-dir /tmp/x -e ...`), because ending the scan there printed the
            # script whole. The cost is a script's own flag value hidden on a tier 3 line
            # (`node --strict deploy.js -e prod`), which is the safe side.
            if _looks_like_script_file(word) and not words[index - 1].startswith("-"):
                break
            index += 1
            continue
        if _INLINE_SCRIPT_FLAG[kind].match(word):
            if index + 1 < len(words):
                found[index + 1] = ""
            index += 2
            continue
        joined = _INLINE_SCRIPT_JOINED[kind].match(word)
        if joined is not None:
            found[index] = joined.group(1)
        index += 2 if word in value_flags else 1
    return found


def _deno_eval_script(words: list[str], start: int, value_flags: frozenset[str]) -> dict[int, str]:
    """`deno eval [flags] SCRIPT`: every plain word after the subcommand and the listed flags'
    values. An unlisted flag's value looks like the script, and the script follows it, so
    naming only the first plain word printed the real script."""
    if words[start + 1 : start + 2] != ["eval"]:
        return {}
    found: dict[int, str] = {}
    index = start + 2
    while index < len(words):
        word = words[index]
        if not word.startswith("-"):
            found[index] = ""
        index += 2 if word in value_flags else 1
    return found
