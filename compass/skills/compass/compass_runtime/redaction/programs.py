"""Which program a command line runs, once its launchers and options are read past."""

from __future__ import annotations

import os
import re
from typing import Final

from .patterns import _CUES, _HTTP_CLI, _HTTP_CLIENTS

_FLAG_CONTROL = (
    r"[\x00-\x08\x0e-\x1f\x7f-\x9f\u00ad\u034f\u061c\u180e\u200b-\u200f"
    r"\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]"
)
_CONTROL_SUFFIX = re.compile(rf"{_FLAG_CONTROL}++")
_LOGIN_RULES = {
    program: row
    for row in _CUES
    if row.kind == "flag" and row.programs and row.surfaces == "all"
    for program in row.programs
}

# `user:password` flags, owned by the HTTP clients that take them. `-u` is also
# `git push -u origin` and `docker run -u 1000:1000`, which name no credential,
# so the flag is a password only for the program that owns it.
_MASK_HTTP_PROGRAMS: Final = frozenset(_HTTP_CLIENTS)
_MASK_HTTPIE_PROGRAMS: Final = frozenset(_HTTP_CLI)
# The words a command may open with before the program itself, each with the
# flags that take a value of their own (`sudo -u bob`, `env -u NAME`).
_MASK_WRAPPERS: Final = {
    "builtin": {},
    "env": {"--unset": 1, "-u": 1, "-S": 1, "-C": 1, "-P": 1},
    "command": {},
    "time": {"-f": 1, "-o": 1},
    "exec": {},
    "nohup": {},
    "rtk": {},
}
# `uv run`, `pnpm exec` and the like: the program follows the second word.
_MASK_RUNNERS: Final = {
    "uv": "run",
    "uvx": "",
    "npx": "",
    "bunx": "",
    "pipx": "run",
    "pnpm": "exec",
    "npm": "exec",
    "poetry": "run",
    "pipenv": "run",
}
# A container runner takes a target before the program, with flags of its own.
# The program is the first word that is one this module knows.
_MASK_CONTAINER_RUNNERS: Final = frozenset({"docker", "podman", "kubectl", "nerdctl"})
_MASK_KNOWN_PROGRAMS: Final = (
    _MASK_HTTP_PROGRAMS | frozenset({"redis-cli", "vault", "aws", "cargo"}) | _MASK_HTTPIE_PROGRAMS
)
_DURATION_RE = re.compile(r"^(?:\d+(?:\.\d*)?|\.\d+)[smhd]?$")
_UV_VALUE_OPTIONS = frozenset(
    {"--with", "--with-requirements", "--python", "-p", "--project", "--directory", "--extra",
     "--group", "--package", "--env-file", "--index"}
)  # fmt: skip


# Programs that run another command: a listed `nice true` is judged as `true`. Each with the
# options that take a value of their own.
_LISTED_WRAPPERS: dict[str, frozenset[str]] = {
    "nice": frozenset({"-n", "--adjustment"}),
    "ionice": frozenset({"-c", "-n", "-p", "-P", "-u"}),
    "sudo": frozenset({"-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-U"}),
    "xargs": frozenset({"-n", "-I", "-P", "-d", "-L", "-s", "-E", "-a"}),
}


_RUNNER_VALUE_OPTIONS = {
    "uv": _UV_VALUE_OPTIONS,
    "npx": frozenset({"-p", "--package"}),
    "bunx": frozenset({"-p", "--package"}),
}
_TIMEOUT_VALUE_OPTIONS = frozenset({"-s", "-k", "--signal", "--kill-after"})


def _after_options(words: list[str], at: int, takes_value: frozenset[str]) -> int:
    while at < len(words) and words[at].startswith("-"):
        if words[at] == "--":
            return at + 1
        at += 2 if words[at] in takes_value else 1
    return at


def _after_timeout(words: list[str], at: int) -> int:
    at = _after_options(words, at, _TIMEOUT_VALUE_OPTIONS)
    return at + 1 if at < len(words) and _DURATION_RE.match(words[at]) else at


def _program(words: list[str], *, login: bool = False) -> int:
    """The index of the program a segment runs, past assignments and wrappers.

    The hook this owner runs rewrites ordinary commands to `rtk <cmd>`, so the
    recorded command carries the prefix; `uv run`, `pnpm exec` and a container's
    `exec` are looked through the same way, and `sudo -u bob` skips the user name.
    """
    index, count = 0, len(words)
    while index < count:
        word = words[index]
        base = os.path.basename(word)
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", word):
            index += 1
        elif base == "timeout":
            index = _after_timeout(words, index + 1)
        elif base in _LISTED_WRAPPERS:
            index = _after_options(words, index + 1, _LISTED_WRAPPERS[base])
        elif base in _MASK_WRAPPERS:
            arity = _MASK_WRAPPERS[base]
            index += 1
            if base == "rtk" and index < count and words[index] in ("proxy", "bypass"):
                index += 1
            while index < count and words[index].startswith("-"):
                index += 1 + arity.get(words[index], 0)
        elif base in _MASK_RUNNERS:
            index += 1
            subword = _MASK_RUNNERS[base]
            if subword and index < count and words[index] == subword:
                index += 1
            index = _after_options(words, index, _RUNNER_VALUE_OPTIONS.get(base, frozenset()))
        elif login and base in _LOGIN_RULES:
            # A docker login username can itself name a known inner program.
            return index
        elif base in _MASK_CONTAINER_RUNNERS:
            for inner in range(index + 1, count):
                if os.path.basename(words[inner]) in _MASK_KNOWN_PROGRAMS:
                    return inner
            return index
        else:
            return index
    return count
