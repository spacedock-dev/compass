"""Which declared check scripts a session's own writes or commands may have changed."""

from __future__ import annotations

import dataclasses
import os
import re
from typing import TYPE_CHECKING, Any

from . import (
    check_results,
    claude_data,
    command_reads,
    project_scripts,
    reader_checks,
    record_text,
    shell_checks,
    shell_lexer,
    tool_entries,
)
from . import sessions as runtime_sessions

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from .config import RuntimeConfig


# Programs whose arguments name the files they change, for a listed script's own name.
_NAMING_WRITERS = frozenset(
    {"cp", "mv", "tee", "chmod", "install", "ln", "dd", "rsync", "touch", "truncate"}
)


# Interpreters that run a script given as their first argument; any option before it (`-c`, `-e`,
# `-i`, `-pi`) makes the script text theirs to run or rewrite, so it is not a plain run.
_SCRIPT_RUNNERS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "python", "python3", "node",
                             "perl", "ruby"})  # fmt: skip


def _names_word(word: str, name: str) -> bool:
    """Whether a word is the file `name`, in any folder, or a string that mentions it as a path:
    `open('check.sh', 'w')` in an interpreter's code names it, and `mycheck.sh` does not."""
    if os.path.basename(word) == name:
        return True
    return re.search(rf"(?<![\w.\-]){re.escape(name)}(?![\w\-])", word) is not None


def _part_names_a_write(
    part: shell_checks._Part, name: str, listed: frozenset[tuple[str, ...]]
) -> bool:
    """Whether one segment that mentions `name` could change it.

    A segment on the closed read-only list only reads it (`cat`, `grep`, `head`, `wc`), and
    running the script is not writing it: the script alone, a listed command, or an interpreter
    given it as its first argument. Anything else that mentions the name withdraws it, an
    interpreter's own code included, since the shell cannot say what that code does.
    """
    words = part.words
    if not words or tuple(words) in listed:
        return False
    if _runs_script(words, name) or not any(_names_word(w, name) for w in (*words[1:], *part.raw)):
        return False
    reads = words[0] in {"cd", "pushd"} or (
        not part.hides_change
        and (
            (shell_lexer._reads_only(part.redirects, words) and not shell_checks._is_check(words))  # noqa: SLF001
            or _views_only(part.redirects, words)
        )
    )
    return not reads


_SHELL_RUNNERS = frozenset({"sh", "bash", "zsh", "dash", "ksh"})
# Viewers outside the closed read-only list that only print or check a file. Kept here, not in
# that list, because the list also decides which commands are timed as checks.
_VIEWERS = frozenset({"jq", "bat", "diff", "nl", "shellcheck"})


def _runs_script(words: list[str], name: str) -> bool:
    """Whether the segment runs the file `name` rather than editing it: the script itself, or an
    interpreter given it as its first operand. A shell may carry options that cannot take code
    (`bash -x check.sh`); any other interpreter's option may (`python3 -c`). `source` and `.`
    run it too."""
    program = os.path.basename(words[0])
    if program == name:
        return True
    rest = words[1:]
    if program in _SHELL_RUNNERS:
        while rest and rest[0].startswith("-") and rest[0] != "--" and "c" not in rest[0]:
            rest = rest[1:]
    elif program not in _SCRIPT_RUNNERS and words[0] not in {"source", "."}:
        return False
    return bool(rest) and os.path.basename(rest[0]) == name


def _views_only(redirects: list[shell_lexer._Redirect], words: list[str]) -> bool:
    """A pure viewer, or an editor-shaped one that was not asked to edit in place."""
    if shell_lexer._writes_a_file(redirects):  # noqa: SLF001
        return False
    program = words[0]
    if program in _VIEWERS or " ".join(words[:2]) == "git blame":
        return True
    if program == "sed":
        return command_reads.sed_is_view(words[1:])
    if program == "awk":
        # A program's own `print > "f"`, `print | "cmd"` and `system(...)` write; a comparison
        # that merely contains `>` also withdraws, the safe side of a name-only match. gawk's
        # `-i`, `--include`, `-l` and `--load` (and `@include`, `@load`) load a library such as
        # `inplace`, and `-f` and `-E` read a program from a file this call does not show, so
        # none of those is a view.
        return not any(
            re.match(r"-[ifEl]|--include|--file|--exec|--load", w) is not None
            or "@include" in w
            or "@load" in w
            or re.search(r"[>|]|system\s*\(", w) is not None
            for w in words[1:]
        )
    return False


_STDIN_OPERATORS = ("<<", "<<-", "<<<")
# Programs that take stdin as data and cannot run or save it as a file the call named, so text a
# pipe carries into one is not carried to a segment that can write. Their own redirect targets are
# judged by name elsewhere.
_DATA_FILTERS = frozenset(
    {"cat", "head", "tail", "sort", "uniq", "cut", "tr", "wc", "grep", "egrep", "fgrep", "rg",
     "less", "more", "column", "fold", "nl", "rev", "tac", "jq", "base64", "xxd", "od", "hexdump",
     "md5sum", "sha1sum", "sha256sum", "shasum", "cksum", "paste", "expand", "unexpand",
     "strings", "fmt"}
)  # fmt: skip


def _stdin_text_withdraws(
    parts: Sequence[shell_checks._Part], name: str, listed: frozenset[tuple[str, ...]], command: str
) -> bool:
    """Whether text that mentions `name` could reach a program that executes it, through stdin.

    The body of a heredoc and a here-string are not words of any segment, and a pipe carries
    an earlier segment's words into the next one, so the per-segment pass cannot see
    `python3 <<'EOF'` with `open('check.sh', 'w')` in the body. A reader on the closed list
    (`cat <<EOF`, `wc -l`) takes the text as data and does not withdraw it.
    """
    # A heredoc body is in no segment, so its text is read from the command: everything after the
    # first line. A name that appears only in another segment of the call is not in it.
    body = command.partition("\n")[2]
    # A here-string's word is blanked in its segment, so its text is the rest of that line.
    in_body = _names_word_in_text(body, name) or any(
        _names_word_in_text(rest.partition("\n")[0], name) for rest in command.split("<<<")[1:]
    )
    # A heredoc inside a substitution is in no segment, only its `$(...)` placeholder is, so a
    # command with a heredoc that hands a placeholder to a program is judged by the program.
    has_heredoc = "<<" in command
    # `fed[i]` is whether a run of pipe-joined segments ending just before `i` carries the text.
    # Built once left to right: walking back from each segment is quadratic in a long pipeline.
    fed = [False] * len(parts)
    carries = False
    for i, part in enumerate(parts):
        fed[i] = carries
        carries = part.joiner.startswith("|") and (
            carries
            or (in_body and any(r.operator.endswith(_STDIN_OPERATORS) for r in part.redirects))
            or bool(
                part.words
                and not _runs_script(part.words, name)
                and any(_names_word(w, name) for w in (*part.words, *part.raw))
            )
        )
    for i, part in enumerate(parts):
        words = part.words
        if not words or tuple(words) in listed or words[0] in {"cd", "pushd"}:
            continue
        if _runs_script(words, name) or words[0] in _DATA_FILTERS:
            continue
        if not part.hides_change and (
            shell_lexer._reads_only(part.redirects, words) or _views_only(part.redirects, words)  # noqa: SLF001
        ):
            continue
        if any(r.operator.endswith(_STDIN_OPERATORS) for r in part.redirects) and (
            in_body or any(_names_word(w, name) for w in (*words, *part.raw))
        ):
            return True
        if has_heredoc and in_body and any("(…)" in w or "`" in w for w in words[1:]):
            return True
        if fed[i]:
            return True
    return False


def _names_word_in_text(text: str, name: str) -> bool:
    return re.search(rf"(?<![\w.\-]){re.escape(name)}(?![\w\-])", text) is not None


def _shell_names(
    command: str, names: frozenset[str], listed: frozenset[tuple[str, ...]] = frozenset()
) -> set[str]:
    """Which of `names` a shell command could change: a redirect target, or any segment that
    mentions the file and is not a read of it.

    Matched by the file's name, so a copy in another folder withdraws it too. A command that will
    not parse, or whose substitution changes something, withdraws every name its text mentions.
    A read-only command (`cat`, `grep`, `head`, `wc`) naming the file does not. What this does not
    see is a script or a variable that builds the path.
    """
    mentioned = {n for n in names if n in command}
    if not mentioned:
        return set()
    try:
        parts = shell_checks._call_parts_once(command)  # noqa: SLF001
    except Exception:  # noqa: BLE001 - a command that will not parse is failed closed
        return mentioned
    found: set[str] = set()
    for part in parts:
        if part.hides_change:
            found |= mentioned
        named = {os.path.basename(t) for t in shell_lexer._file_targets(part.redirects)}  # noqa: SLF001
        if part.words and os.path.basename(part.words[0]) in _NAMING_WRITERS:
            named |= {os.path.basename(w) for w in part.words[1:]}
        found |= names & named
        found |= {n for n in mentioned if _part_names_a_write(part, n, listed)}
    found |= {n for n in mentioned - found if _stdin_text_withdraws(parts, n, listed, command)}
    return found


# A setting that changes which shell or binary a package manager runs a script with. Neither
# `ignore-scripts` (it skips the hooks around a named script, which `npm test` and `pnpm test` still
# run, measured 2026-11-01) nor a registry or an auth token is one.
_SCRIPT_SETTING_RE = re.compile(r"script[-_]?shell|yarn[-_]?path", re.IGNORECASE)
_SHARED_NPM_CONFIG = ("npm", "pnpm", "yarn")
_WRITTEN_TEXT_KEYS = ("content", "new_string", "old_string", "new_source")


def _script_shell_tokens(managers: Iterable[str]) -> set[str]:
    return {project_scripts.SCRIPT_SHELL_PREFIX + manager for manager in managers}


def _config_command_managers(words: list[str]) -> tuple[str, ...]:
    """The managers a `config set` of a script setting, or a `yarn set version`, steers."""
    if words[:1] == ["corepack"]:
        words = words[1:]
    if not words or os.path.basename(words[0]) not in _SHARED_NPM_CONFIG:
        return ()
    program = os.path.basename(words[0])
    args = [word for word in words[1:] if not word.startswith("-")]
    if program == "yarn" and (
        args[:2] in (["set", "version"], ["policies", "set-version"])
        or (args[:2] == ["config", "set"] and any(map(_SCRIPT_SETTING_RE.search, args[2:])))
    ):
        return ("yarn",)
    if program == "yarn":
        return ()
    # npm and pnpm write the user-level file the other managers read too.
    if args[:2] in (["config", "edit"], ["c", "edit"]):
        return _SHARED_NPM_CONFIG
    keys = args[2:] if args[:2] in (["config", "set"], ["c", "set"]) else []
    if args[:1] == ["set"]:
        keys = args[1:]
    return _SHARED_NPM_CONFIG if any(map(_SCRIPT_SETTING_RE.search, keys)) else ()


# Git subcommands that name a file without changing what it holds. `checkout` and `restore` can
# change it, and any subcommand not listed fails closed.
_GIT_READS_OR_STAGES = frozenset(
    {"add", "commit", "status", "diff", "log", "show", "rm", "blame", "grep", "ls-files"}
)
_COPIERS = frozenset({"cp", "mv", "install", "rsync", "ln"})


def _part_sets_config_file(part: shell_checks._Part, name: str) -> bool:
    """Whether one segment could change what the config file `name` holds: a redirect into it, a
    copy or link with it as the destination, or any other segment that names it and is not a read.
    Staging, committing, reading, copying it elsewhere and removing it do not."""
    if name in {os.path.basename(target) for target in shell_lexer._file_targets(part.redirects)}:  # noqa: SLF001
        return True
    words = part.words
    if not words or not any(_names_word(w, name) for w in (*words[1:], *part.raw)):
        return False
    program = os.path.basename(words[0])
    if program == "rm":
        return False
    # Spelled with a space so the runtime still has one module naming the program quoted.
    if f"{program} ".startswith("git "):
        subcommand = next((w for w in words[1:] if not w.startswith("-")), "")
        return subcommand not in _GIT_READS_OR_STAGES
    if program in _COPIERS:
        operands = [w for w in words[1:] if not w.startswith("-")]
        return bool(operands) and os.path.basename(operands[-1]) == name
    return _part_names_a_write(part, name, frozenset())


def _shell_script_shell_managers(command: str) -> set[str]:
    """The managers whose script shell a shell command sets: by `config set`, or by writing a
    config file they read, whatever it holds, since the text may come from another file."""
    files = project_scripts.SCRIPT_SETTING_FILES
    mentioned = {name for name in files if name in command}
    try:
        parts = shell_checks._call_parts_once(command)  # noqa: SLF001
    except Exception:  # noqa: BLE001 - a command that will not parse is failed closed
        managers = {m for name in mentioned for m in files[name]}
        return {*managers, *_SHARED_NPM_CONFIG} if _SCRIPT_SETTING_RE.search(command) else managers
    written = {
        name
        for part in parts
        for name in mentioned
        if part.hides_change or _part_sets_config_file(part, name)
    }
    managers = {m for name in written for m in files[name]}
    for part in parts:
        managers.update(_config_command_managers(part.words))
    return managers


def _tool_script_shell_managers(path: str, tool_input: dict[str, Any]) -> tuple[str, ...]:
    """The managers a file tool's write of a config file steers: by the setting the text it
    carries names, or by the file alone where the tool carries no text (a Codex patch)."""
    managers = project_scripts.SCRIPT_SETTING_FILES.get(os.path.basename(path), ())
    texts = [tool_input[key] for key in _WRITTEN_TEXT_KEYS if key in tool_input]
    edits = tool_input.get("edits")
    for edit in edits if isinstance(edits, list) else ():
        texts += [edit[key] for key in _WRITTEN_TEXT_KEYS if isinstance(edit, dict) and key in edit]
    if not texts and not isinstance(edits, list):
        return managers
    return (
        managers if any(isinstance(t, str) and _SCRIPT_SETTING_RE.search(t) for t in texts) else ()
    )


def _written_declaring_files(
    parent: list[dict[str, Any]],
    children: Sequence[list[dict[str, Any]]],
    *,
    also: frozenset[str] = frozenset(),
    listed: frozenset[tuple[str, ...]] = frozenset(),
    calls: Iterable[tuple[float, str, str, str, dict[str, Any], str]] | None = None,
) -> frozenset[str]:
    """The declaring-file names, the reader's listing and each name in `also` that the session
    wrote, in any folder. `calls` is another harness's own call stream, in the tally's shape
    (`codex_calls`), read in place of the Claude Code records.

    By file name alone, so a write anywhere withdraws that kind: a session that wrote a
    `package.json` is not trusted to have left another one alone. A write tool names its file. A
    shell command that mentions the listing or a listed script counts as writing it unless it only
    reads it (`cat`, `grep`, `head`, `wc`) or runs the script (`_shell_names`): a redirect, a `cp`,
    a `tee`, a `sed -i` or an interpreter's own code all do. What it does not see is a script or a
    variable that builds the path. A shell write of a declaring file is decided by the work
    tree's contents, compared with the base commit's (`project_scripts`). Read through
    `_claude_tool_uses`, the one place a tool call's input is read.
    """
    watched = frozenset(
        (
            *project_scripts.DECLARING_FILES,
            *project_scripts.STEERING_FILES,
            reader_checks.FILENAME,
            *also,
        )
    )
    found: set[str] = set()
    streams: list[Iterable[tuple[float, str, str, str, dict[str, Any], str]]] = (
        [calls]
        if calls is not None
        else [
            check_results._claude_tool_uses(parent),  # noqa: SLF001
            *(check_results._claude_tool_uses(c, sidechain=True) for c in children),  # noqa: SLF001
        ]
    )
    for stream in streams:
        for _at, _cwd, _call_id, name, tool_input, _worker in stream:
            path = tool_input.get("file_path") or tool_input.get("notebook_path")
            if name in (*tool_entries._WRITE_TOOLS, tool_entries.CODEX_PATCH_TOOL) and isinstance(  # noqa: SLF001
                path, str
            ):
                found |= _script_shell_tokens(_tool_script_shell_managers(path, tool_input))
                if os.path.basename(path) in watched:
                    found.add(os.path.basename(path))
                continue
            command = tool_input.get("command")
            if name == "Bash" and isinstance(command, str):
                # Fails closed like the listing: a command that names a package-manager config
                # file may have written it, and which script a runner starts follows from it.
                found.update(n for n in project_scripts.STEERING_FILES if n in command)
                found |= _script_shell_tokens(_shell_script_shell_managers(command))
                found |= _shell_names(command, also | {reader_checks.FILENAME}, listed)
    return frozenset(found)


def _steered_writes(written: frozenset[str]) -> frozenset[str]:
    return frozenset(w for w in written if w.startswith(project_scripts.SCRIPT_SHELL_PREFIX))


def _only_steered(steered: frozenset[str]) -> project_scripts.Declarations | None:
    """Declarations that hold no script, only the managers a session changed the shell of."""
    if not steered:
        return None
    return dataclasses.replace(
        project_scripts.Declarations("", "", {}, {}, {}), listing_writes=steered
    )


def _declared_scripts(  # noqa: PLR0913 - existing inputs plus an opt-in outline metadata sink
    config: RuntimeConfig,
    transcript_path: str,
    began_in: str,
    parent: list[dict[str, Any]],
    children: Sequence[list[dict[str, Any]]],
    *,
    prior_writes: frozenset[str] = frozenset(),
    calls: Sequence[tuple[float, str, str, str, dict[str, Any], str]] | None = None,
    known_start: tuple[float | None] | None = None,
    observed_writes: set[str] | None = None,
) -> project_scripts.Declarations | None:
    """What counts as a check beyond the closed list for the session, or None where nothing can.

    The project's own scripts: the base commit is the one HEAD was on at the transcript's first
    stamped record, since Compass does not record the commit a session began on; a clipped read
    falls back to its oldest record, which is later, and the work tree comparison still refuses
    a changed declaration (one script at a time for a `package.json`; for a Makefile or justfile,
    any change outside the recipes withdraws the file). And the commands the reader listed for the
    project, which no git read is needed for. A page of the paged reader holds only its own rows,
    so the names an earlier page saw written ride in as `prior_writes`, since no work tree
    comparison covers them.

    `known_start` is supplied by a reader that already admitted the head under its own budget.
    Its single value may be None: an unknown head time must not fall back to this page's time.
    `observed_writes` optionally collects the full canonical withdrawal identities for bounded
    outline reconciliation; it changes neither returned declarations nor ordinary pagination.
    """
    if not began_in:
        written = _written_declaring_files(parent, children, calls=calls) | prior_writes
        if observed_writes is not None:
            observed_writes.update(written)
        steered = _steered_writes(written)
        return _only_steered(steered)
    loaded: project_scripts.Declarations | None = None
    # `--no-git` means no git command runs in any repository, and this reader runs git reads of
    # its own (`git_status.read_committed`).
    if config.git_probe_enabled:
        start = (
            known_start[0]
            if known_start is not None
            else claude_data.head_start(config, transcript_path) or record_text._oldest_at(parent)  # noqa: SLF001
        )
        loaded = project_scripts.load(began_in, start) if start is not None else None
        if loaded is not None and not loaded.files:
            loaded = None
    return _declared_from_inputs(
        began_in,
        parent,
        children,
        loaded,
        reader_checks.for_project(config, began_in, shell_checks.listed_entry_refusal),
        prior_writes=prior_writes,
        calls=calls,
        observed_writes=observed_writes,
    )


def _declared_from_inputs(
    began_in: str,
    parent: list[dict[str, Any]],
    children: Sequence[list[dict[str, Any]]],
    loaded: project_scripts.Declarations | None,
    entries: Sequence[str],
    *,
    prior_writes: frozenset[str] = frozenset(),
    calls: Sequence[tuple[float, str, str, str, dict[str, Any], str]] | None = None,
    observed_writes: set[str] | None = None,
) -> project_scripts.Declarations | None:
    """Apply whole-corpus withdrawals to acquired metadata, without source/git reads.

    Checkout-root resolution is bounded filesystem metadata; acquisition of the
    declaration bodies and reader listing belongs to the caller.
    """
    if loaded is not None and not loaded.files:
        loaded = None
    listed = frozenset(words for entry in entries if (words := shell_checks._listed_words(entry)))  # noqa: SLF001
    scripts = frozenset(os.path.basename(w[0]) for w in listed if "/" in w[0])
    written = (
        _written_declaring_files(parent, children, also=scripts, listed=listed, calls=calls)
        | prior_writes
    )
    if observed_writes is not None:
        observed_writes.update(written)
    # A listing the reader never made is not withdrawn, and the page does not say it was.
    wrote_listing = reader_checks.FILENAME in written and bool(listed)
    steered = _steered_writes(written)
    if loaded is None and not listed and not steered:
        return None
    if loaded is None:
        loaded = project_scripts.Declarations("", "", {}, {}, {})
    if listed:
        root = runtime_sessions.checkout_root(began_in)
        loaded = dataclasses.replace(
            loaded,
            listed=listed,
            listed_root=os.path.realpath(root) if root else "",
            listing_writes=written & (scripts | {reader_checks.FILENAME}) | steered,
            memo={},
        )
    elif steered:
        loaded = dataclasses.replace(loaded, listing_writes=steered, memo={})
    return loaded.without(written, withdraw_listing=wrote_listing)
