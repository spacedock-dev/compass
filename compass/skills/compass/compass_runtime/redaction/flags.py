"""Command flags, launchers and positional operands."""

from __future__ import annotations

import os
import re
from bisect import bisect_left
from functools import cache, lru_cache
from typing import TYPE_CHECKING, Final

from .patterns import (
    _AUTH_NAME,
    _BREAK_CHARS,
    _CODE_VALUE_RE,
    _CUES,
    _FLAG_NAME,
    _HTTP_CLI,
    _HTTP_CLIENTS,
    _LONG_JOINS,
    _MASK_PROSE_LINE_BREAK,
    _ODD_BREAK,
    _SECRET_MARKER,
    _alternatives,
    _names,
    _pattern,
)
from .spans import (
    _secret_span,
    _SecretSpan,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


# An unfinished quote can enclose another cue. Scan from each flag, leaving
# the original complete-value recognizer free to find those inner matches.
_FLAG_CONTROL = (
    r"[\x00-\x08\x0e-\x1f\x7f-\x9f\u00ad\u034f\u061c\u180e\u200b-\u200f"
    r"\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]"
)
_FLAG_CONTROL_JOIN = rf"={_FLAG_CONTROL}++|{_FLAG_CONTROL}++(?:={_FLAG_CONTROL}*+)?"
_FLAG_SEPARATOR = rf"(?:(?P<control>{_FLAG_CONTROL_JOIN})|=)"
# Only admit short flags here with a hidden join. Ordinary -p arguments
# depend on the program (including pytest's plugin options).
_JOINED_FLAG = rf"(?:{_FLAG_NAME}|-p(?==?{_FLAG_CONTROL}))"
# Tabs and ordinary newlines alone carry no more evidence than a space.
_SHORT_GAP = rf"(?:[\t{_BREAK_CHARS}]|{_FLAG_CONTROL})"
_SHORT_BREAK = (
    rf"-p(?:=[\t{_BREAK_CHARS}]++|[\t{_BREAK_CHARS}]++="
    rf"|[\t\r\n]*+(?:[{_ODD_BREAK}]|{_FLAG_CONTROL}){_SHORT_GAP}*+=?)"
)
_FLAG_START = re.compile(
    rf"(?<![\w-])(?:(?P<short>{_SHORT_BREAK})|{_JOINED_FLAG}(?:{_FLAG_SEPARATOR}|\s+))"
)
_FLAG_ARGUMENT = re.compile(rf"{_JOINED_FLAG}(?:{_FLAG_SEPARATOR}(?P<value>.*))?")
_FLAG_INVISIBLE = re.compile(rf"(?<![\w-])({_JOINED_FLAG})(?:{_FLAG_CONTROL_JOIN})")
# A slash command also reads tags as spaces. Masking the tag alone
# before that reading would leave the flag's actual argument visible.
_FLAG_TAGS = re.compile(r"(?:</?[a-z][a-z0-9_-]*/?>[ \t]*+)++", re.IGNORECASE)
_FLAG_COMMA = re.compile(r",[ \t]*")
_FLAG_BARE = re.compile(r"""[^\s"'\x60,;&)]++""")


# Keep the original alternation and command cursor independent. In particular,
# consuming --password as the value of --passwd must not expose the next word.
_PRIMARY_FLAGS = frozenset(_names("flag", "primary"))
_LONG_FLAGS = tuple(row for row in _CUES if row.kind == "flag" and row.joins == _LONG_JOINS)
_NEW_NAMES = "|".join(
    ("(?i:" + _alternatives(row.names) + ")" if row.case == "fold" else _alternatives(row.names))
    for row in _LONG_FLAGS
    if row.value != "primary"
)
COMPOUND_CREDENTIAL_FLAG: Final = (
    r"(?i:--(?!(?:no|ask|prompt)[-_])"
    r"(?!(?:(?:sort|partition|primary|cache|public|foreign|group-by)-key|two-pass)(?![\w-]))"
    rf"(?:[a-z0-9]+[-_])+{_pattern('terminal')})"
)
_ADDITIONAL_FLAG = rf"(?:{_NEW_NAMES}|{COMPOUND_CREDENTIAL_FLAG})"
_FLAG_JOIN = rf"(?:(?:{_FLAG_CONTROL_JOIN})[ \t]*+|=|[^\S{_BREAK_CHARS}]++)"
_FLAG_HINT = re.compile(
    _alternatives((*_names("terminal"), *(name[2:] for row in _LONG_FLAGS for name in row.names))),
    re.IGNORECASE,
)
_ADDITIONAL_START = re.compile(rf"(?<![\w-]){_ADDITIONAL_FLAG}{_FLAG_JOIN}")
_WORD_FLAG = re.compile(rf"(?:{_FLAG_NAME}|{_ADDITIONAL_FLAG})(?:{_FLAG_JOIN}|$)")
_NEW_VALUE = re.compile(rf"""(?:"[^"{_BREAK_CHARS}]*+|'[^'{_BREAK_CHARS}]*+|[^\s"'\x60,;&)]+)""")
_CONTROL_SUFFIX = re.compile(rf"{_FLAG_CONTROL}++")
_LOGIN_RULES = {
    program: row
    for row in _CUES
    if row.kind == "flag" and row.programs and row.surfaces == "all"
    for program in row.programs
}
_LOGIN_FLAGS = tuple(sorted({name for row in _LOGIN_RULES.values() for name in row.names}))
_COMMAND_TOKEN = re.compile(
    rf"""[;|&{_BREAK_CHARS}]|(?:[^\s;|&'"]++|"[^"{_BREAK_CHARS}]*+"?|'[^'{_BREAK_CHARS}]*+'?)++"""
)
_COMMAND_ENDS = frozenset(";|&\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029")


_DOCKER_GLOBAL_VALUES = frozenset({"--config", "--context", "-c", "--host", "-H"})
_DOCKER_RUN_VALUES = frozenset({"--name", "--env", "-e", "--user", "-u", "-p", "--publish", "-w"})


def _login_program(words: list[str]) -> tuple[str, int]:
    start = _program(words, login=True)
    # An operand named after a client is not itself a command. Accept
    # explicit introductions, stopping at the first option.
    if start < len(words) and os.path.basename(words[start]) not in _LOGIN_RULES:
        while start < len(words) and not words[start].startswith("-"):
            if words[start].lower() in ("run", "use"):
                start += 1
                break
            start += 1
    if start >= len(words):
        return "", len(words)
    program = os.path.basename(words[start])
    at = start + 1
    if program == "docker":
        at = _after_options(words, at, _DOCKER_GLOBAL_VALUES)
        if at < len(words) and words[at] in ("exec", "run"):
            # Skip the container or image before considering its child.
            start = _after_options(words, at + 1, _DOCKER_RUN_VALUES) + 1
            if start >= len(words):
                return "", len(words)
            program = os.path.basename(words[start])
            at = start + 1
    return program, at


def _login_values(words: list[str]) -> Iterator[tuple[int, int]]:
    program, at = _login_program(words)
    row = _LOGIN_RULES.get(program)
    if row is None:
        return
    if row.subcommand:
        if tuple(words[at : at + len(row.subcommand)]) != row.subcommand:
            return
        at += len(row.subcommand)
    skip = False
    for index in range(at, len(words)):
        word = words[index]
        if skip:
            skip = False
            continue
        if program == "sshpass":
            if not word.startswith("-"):
                break
            if word in ("-f", "-d", "-P"):
                skip = True
                continue
        if word == "--":
            break
        if word[:2] not in row.names:
            continue
        target = index
        offset = 2
        if len(word) == 2 or _CONTROL_SUFFIX.fullmatch(word, 2):
            if "space" not in row.joins or index + 1 == len(words):
                continue
            target += 1
            skip = program == "sshpass"
            offset = 0
        elif "glued" not in row.joins:
            continue
        value = words[target]
        if row.value == "login":
            colon = value.find(":", offset)
            if colon < 0:
                continue
            offset = colon + 1
        if offset < len(value):
            yield target, offset


def _command_spans(text: str) -> Iterator[_SecretSpan]:
    if (
        "-" not in text
        or not any(flag in text for flag in _LOGIN_FLAGS)
        or not any(name in text for name in _LOGIN_RULES)
    ):
        return
    words: list[str] = []
    offsets: list[int] = []

    def segment() -> Iterator[_SecretSpan]:
        for index, offset in _login_values(words):
            first = offsets[index] + offset
            last = offsets[index] + len(words[index])
            if text[first] in "'\"":
                first += 1
            if first < last:
                yield _secret_span(first, last, _SECRET_MARKER, contextual=True)

    for token in _COMMAND_TOKEN.finditer(text):
        if token[0] in _COMMAND_ENDS:
            yield from segment()
            words.clear()
            offsets.clear()
        else:
            word = token[0].strip("'\"")
            words.append(word)
            offsets.append(token.start() + len(token[0]) - len(token[0].lstrip("'\"")))
    yield from segment()


# A prose apostrophe is not a shell quote. Read possible command starts
# independently of the quoted tokenizer. Adjacent starts bound each scan.
_LOGIN_START = re.compile(rf"(?<![\w.-])(?:{_alternatives(_LOGIN_RULES)})(?=\s)")
_PASTE_TOKEN = re.compile(
    r"""\\(?:\r?\n|[ \t]++)|[;|&\r\n`)]"""
    r"""|"[^"\r\n]*+"?|'[^'\r\n]*+'?|[^\s;|&`)]++"""
)
_INTRO = re.compile(r"""(?:^|[\s](?:run|use)|[.!?]\s|(?<!-)[-*+•:\x60('"\n])\s*$""", re.IGNORECASE)


# The second reading finds a prompt, a bullet or another mark, then words that
# do nothing but start the client: `sudo -E`, `docker exec -it c`.
_PATH_PART = r"""[^\s`'"(:;|&<>=,/\\]"""
_CLIENT_PATH = re.compile(
    rf"""(?:(?<![^\s`'"(:])(?:[A-Za-z]:)?{_PATH_PART}*+[/\\](?:{_PATH_PART}++[/\\])*+)?$"""
)
# A price or a share can end in the same character, so a prompt glued to a word
# needs the `@`, `~`, `:` or path a shell puts there (`me@host:~$`).
_PROMPT = (
    r"""(?:(?<![^\s`(])|(?<=[\s(]['"]))(?:(?:(?<!\d\s)%|[$#>])(?=[\s\w./~]|$)"""
    r"""|(?:[\u276f\u279c\u2717\u00bb\u203a\u03bb]|>{2,3}"""
    r"""|(?:ba|z|da|k)?sh-[\d.]++[$#%]|PS>|git:\([^\s()]*+\)"""
    r"""|(?!/>)(?=[^\s<]*[@~:\])/\\])[^\s<`'"(]++(?<=[$%#>]))(?=\s))"""
)
_LAUNCH_MARK = re.compile(
    rf"""(?P<prompt>{_PROMPT})|['"`(:;|&{_BREAK_CHARS}]|[.!?](?=\s)"""
    r"""|(?<![^\s`'"(])(?:[*+\u2022\u2013\u2014-]|\d{1,3}[.)])(?=\s)"""
    r"""|(?<!\S)(?P<run>(?i:run|use))(?=\s)"""
)
_LAUNCH_WORD = re.compile(r"""(?:[^\s'"]++|"[^"]*+"?|'[^']*+'?)++""")
_LAUNCH_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
# A quote inside a quoted document is escaped, and so is the one closing it.
_OPEN_QUOTE = re.compile(r"""(?<![^\s`(\[={:,])(\\*+['"])""")
# Each launcher: how many words of its own precede the command (a host, a
# container, a duration), the options known to take no value, and those known
# to take the next word. A word after any other option may be its value.
_LAUNCHERS: Final[dict[str, tuple[int, frozenset[str], frozenset[str]]]] = {
    name: (own, frozenset(plain.split()), frozenset(valued.split()))
    for names, own, plain, valued in (
        ("builtin command exec nohup setsid caffeinate rtk xargs nice ionice stdbuf", 0, "", ""),
        ("strace npx bunx uvx", 0, "", ""),
        (
            "sudo doas",
            0,
            """-A -b -E -H -i -k -K -n -P -s -S --askpass --background --login
            --non-interactive --preserve-env --set-home --shell --stdin""",
            "",
        ),
        ("env", 0, "- -i -0 -v --ignore-environment --null --debug", ""),
        ("time", 0, "-p -v -l -a --portability --verbose", ""),
        ("watch", 0, "-d -t -b -e -g -c -x", ""),
        ("timeout", 1, "-v --foreground --preserve-status --verbose", ""),
        (
            "ssh",
            1,
            "-4 -6 -A -a -C -f -G -K -k -N -n -q -T -t -tt -v -X -x -Y -y",
            "-b -c -D -E -e -F -I -i -J -L -l -m -O -o -p -Q -R -S -W -w",
        ),
        ("chroot gosu su-exec", 1, "", ""),
    )
    for name in names.split()
}
_CONTAINER_LAUNCHERS = frozenset(
    {"docker", "podman", "nerdctl", "kubectl", "oc", "docker-compose", "podman-compose"}
)
_CONTAINER_FLAGS = frozenset(
    {"-i", "-t", "-d", "-it", "-ti", "-dit", "-itd", "--interactive", "--tty", "--detach"}
    | {"--rm", "--init", "--privileged"}
)
# `docker run --name mysql -p 3306:3306` publishes a port of a container that
# is only named after a client.
_CONTAINER_VALUES = frozenset(
    re.split(
        r"\s+",
        """-e --env --env-file -v --volume --mount --volumes-from --tmpfs -p --publish -w --workdir
        -u --user -l --label --name --network --net --network-alias --link --add-host -h --hostname
        --entrypoint --platform --restart --pull -m --memory --cpus --shm-size --gpus --device --dns
        --cap-add --cap-drop --security-opt --ulimit --log-driver --log-opt --ip""",
    )
)


def _starts_launch(raw: str) -> bool:
    word = raw.strip("'\"")
    name = word.rpartition("/")[2]
    return (
        name in _LAUNCHERS
        or name in _CONTAINER_LAUNCHERS
        or name in _MASK_RUNNERS
        or name.lower() in ("run", "use", "\\")
        or _LAUNCH_ASSIGNMENT.match(word) is not None
    )


def _launches(words: list[str]) -> bool:
    """Whether these words do nothing but start the program after them."""
    verbs: tuple[str, ...] = ()
    plain: frozenset[str] = frozenset()
    valued: frozenset[str] = frozenset()
    own = guessed = 0
    launched = value = known = False
    for raw in words:
        word = raw.strip("'\"")
        name = word.rpartition("/")[2]
        if word == "\\":
            continue
        if launched and word.startswith("-"):
            value = word not in plain and word != "--" and "=" not in word
            known = word in valued
            continue
        if known:
            value = known = False
            continue
        if verbs and (word in verbs or not value):
            if word in verbs:
                own, guessed = int(plain is _CONTAINER_FLAGS), 0
                valued = _CONTAINER_VALUES if own else valued
                verbs = ()
            elif word not in ("compose", "container"):
                return False
        elif name in _LAUNCHERS:
            own, plain, valued = _LAUNCHERS[name]
            guessed = 0
        elif name in _CONTAINER_LAUNCHERS:
            verbs, plain, valued = ("exec", "run"), _CONTAINER_FLAGS, frozenset()
        elif verb := _MASK_RUNNERS.get(name):
            verbs, plain, valued = (verb,), frozenset(), frozenset()
        elif value:
            guessed += 1
        elif not _LAUNCH_ASSIGNMENT.match(word):
            if not own:
                return False
            own -= 1
        launched, value = True, False
    # A guessed value may have been the launcher's own word instead. The word
    # after an option known to take one is that option's value, not a program.
    return not verbs and not known and own <= guessed


@lru_cache(maxsize=16)
def _closing(mark: str) -> re.Pattern[str]:
    """The quote that closes this one, escaped as often as it is."""
    return re.compile(r"(?<!\\)" + re.escape(mark))


def _launch_quote(line: str) -> str | None:
    """The quote still open around a launched client, "" for none, or None
    when nothing at the end of this line launches one."""
    path = _CLIENT_PATH.search(line)
    body = line[: path.start()] if path else line
    glued = body[-1:].strip() != ""
    for mark in reversed(list(_LAUNCH_MARK.finditer(body))):
        if glued and mark.end() < len(body):
            return None
        # Most marks precede ordinary words. Splitting all of those again for
        # each mark made a line of quoted operands several times slower.
        first = _LAUNCH_WORD.search(body, mark.end())
        if first and mark[0] != "\u279c" and not _starts_launch(first[0]):
            continue
        words = _LAUNCH_WORD.findall(body, mark.end())
        if words and words[0].lower() in ("run", "use"):
            del words[0]
        # An option may take the word `run` itself (`grep -e Run`).
        if mark["run"] and re.search(r"(?:^|\s)--?\w", body[: mark.start()]):
            continue
        # The directory after a themed prompt's arrow is not a launcher.
        if _launches(words) or (mark[0] == "\u279c" and _launches(words[1:])):
            at = 0
            while quote := _OPEN_QUOTE.search(body, at):
                close = _closing(quote[1]).search(body, quote.end())
                if not close:
                    return quote[1]
                at = close.end()
            return ""
    return None


def _introduced(prefix: str) -> str | None:
    """How the prefix introduces a client: "" for the original reading, the
    opening quote for a quoted launcher, or None when it does not."""
    intro = _INTRO.search(prefix)
    if intro and intro[0].strip().lower() not in ("run", "use"):
        return ""
    if intro and not re.search(r"(?:^|\s)-", prefix[: intro.start()]):
        return ""
    # A bullet may introduce a launcher or the path to the client.
    # Keep this second reading within the same bounded prefix.
    launcher = re.search(
        r"""(?:^|(?<!\S)[*+•$-]|[:`('"])[ \t]*+(?:(?i:run|use)[ \t]++)?"""
        r"""(?:sudo[ \t]++|docker[ \t]++exec[ \t]++[\w.-]++[ \t]++)?(?:/(?:[\w.-]++/)*+)?$""",
        prefix,
    )
    if not launcher:
        return None
    if launcher[0][0] not in "'\"":
        return ""
    before = prefix[: launcher.start()]
    return "\\" * (len(before) - len(before.rstrip("\\"))) + launcher[0][0]


# A host, a username or another option's value can itself name a client.
_HOST_OR_USER = re.compile(r"\s(?:-h|-u|--host|--user|--username)[ \t]+$")
_CLIENT_VALUE = re.compile(
    r"""\s--?[\w-]++(?:(?P<joined>[ \t]*+=[ \t]*+)|(?:[ \t]|\\\r?\n)++)(?:[^\s'"]*[/:@=])?$"""
)
_REST_OF_QUOTE = {q: re.compile(rf"[^{q}\r\n]*+(?P<close>{q}?)") for q in "'\""}
# `-p's prompt` is a possessive, not a quote left open to the end of the line.
_POSSESSIVE = re.compile(r"s(?=\s)")


def _ends_command(token: str) -> bool:
    return token in _COMMAND_ENDS or token in ("`", ")")


_LINE_END = re.compile(r"[\r\n]|$")


class _Quoted:
    """A run of clients inside one quoted argument, and how far its commands
    have been read across it. The whole text is the outermost run."""

    def __init__(self, first: int, last: int, outer: _Quoted | None) -> None:
        self.first = self.through = first
        self.last = last
        self.outer = outer


class _LoginEnds:
    """Where the words of each pasted login end: at the first later client that
    is not part of it. A client an option names is still read on its own, but
    only the first command of a run extends across it, so no suffix is read
    repeatedly. Ask in order."""

    def __init__(self, text: str, starts: list[re.Match[str]]) -> None:
        self.text = text
        self.starts = [start.start() for start in starts]
        self.names = [start.end() for start in starts]
        self.through = self.original = 0
        self.runs = [_Quoted(0, len(starts), None)]
        self.found: dict[str, tuple[int, int]] = {}

    def end(self, number: int, *, launched: Callable[[int], bool] | None) -> int:
        end = self.original = self._original(number)
        return end if launched is None else max(end, self._wider(number, launched))

    def _at(self, stop: int) -> int:
        return self.starts[stop] if stop < len(self.starts) else len(self.text)

    def _between(self, stop: int) -> str:
        return self.text[self.names[stop - 1] : self.starts[stop]]

    def _original(self, number: int) -> int:
        """Hosts and usernames only. The output cutoff counts this reading, so
        a wider one is added beside it and never replaces it."""
        stop = number + 1
        if number >= self.through:
            while stop < len(self.starts) and _HOST_OR_USER.search(self._between(stop)):
                stop += 1
            self.through = stop
        end = self._at(stop)
        if stop < len(self.starts) and self.text[end - 1] in "'\"":
            # A leading client name would leave an empty quoted value.
            quoted = _PASTE_TOKEN.match(self.text, end - 1)
            if quoted and quoted[0][-1] == self.text[end - 1]:
                end = quoted.end()
        return end

    def _wider(self, number: int, launched: Callable[[int], bool]) -> int:
        """Any option's value, and a quoted argument that opens on a client."""
        while self.runs[-1].last <= number:
            self.runs.pop()
        run = self.runs[-1]
        while run.outer and number < run.first:
            run = run.outer
        # A command inside a quoted argument cannot continue past its quote.
        # Its own words are still read: the outer command holds them as one.
        chain = number >= run.through
        inside = []
        stop = number + 1
        while stop < run.last:
            if quoted := self._quoted_end(stop):
                first, stop = stop, min(run.last, bisect_left(self.starts, quoted))
                inside.append(_Quoted(first, stop, run))
            elif chain and self._names_client(stop, launched):
                stop += 1
            else:
                break
        if chain:
            run.through = stop
            self.runs.extend(reversed(inside))
        return self._at(stop)

    def _quoted_end(self, stop: int) -> int:
        """The end of the argument whose quote this client directly follows.
        An unclosed quote holds the rest of its line, as it does without one."""
        at = self.starts[stop]
        if self.text[at - 1] not in "'\"":
            return 0
        first = at - 1
        while first and self.text[first - 1] == "\\":
            first -= 1
        end = self._next("", _LINE_END, at)
        mark = self.text[first:at]
        close = self._next(mark, _closing(mark), at)
        return close + len(mark) if close < end else end

    def _next(self, kind: str, pattern: re.Pattern[str], at: int) -> int:
        """Where this is next found. Every client on a long line shares it."""
        asked, found = self.found.get(kind, (0, -1))
        if not asked <= at <= found:
            match = pattern.search(self.text, at)
            found = match.start() if match else len(self.text)
            self.found[kind] = (at, found)
        return found

    def _names_client(self, stop: int, launched: Callable[[int], bool]) -> bool:
        """Whether the words before this client make it an option's value."""
        between = self._between(stop)
        option = _CLIENT_VALUE.search(between)
        if not option or any(_ends_command(token[0]) for token in _PASTE_TOKEN.finditer(between)):
            return False
        # `sudo -E mysql` starts a command of its own. `-E` takes no value.
        return bool(option["joined"] or _HOST_OR_USER.search(between)) or not launched(stop)


_PUNCTUATED = re.compile(r"\S++")
_ESCAPED_QUOTE = re.compile(r"""\\++['"]""")
# The joined view spells the ellipsis with three dots.
_MASKED = re.compile(re.escape(_SECRET_MARKER).replace("\u2026", r"(?:\u2026|\.{3})"))


def _login_forms(text: str, first: int, last: int, *, launched: bool) -> Iterator[_SecretSpan]:
    yield _secret_span(first, last, _SECRET_MARKER, contextual=True)
    if not launched:
        if text[last - 1] == "." and last - first > 1:
            yield _secret_span(first, last - 1, _SECRET_MARKER, contextual=True)
        return
    # The quotes a nested shell reads are not part of the value either.
    if escaped := _ESCAPED_QUOTE.match(text, first, last):
        end = escaped.end() + len(text[escaped.end() : last].rstrip("\\'\""))
        if end > escaped.end():
            yield _secret_span(escaped.end(), end, _SECRET_MARKER, contextual=True)
    # A value three shells deep is followed by each one's closing quote.
    bare = first + len(text[first:last].rstrip("\\'\""))
    if first < bare < last and "\\" in text[bare:last]:
        yield _secret_span(first, bare, _SECRET_MARKER, contextual=True)
    # An echo can leave off the punctuation after a value, or after one word
    # of a quoted value. Short words would scrub ordinary output.
    for word in _PUNCTUATED.finditer(text, first, last):
        bare = word.start() + len(word[0].rstrip(".,;:!?)`"))
        if bare == word.end():
            continue
        if word.end() == last and bare > first:
            yield _secret_span(first, bare, _SECRET_MARKER, contextual=True)
        if word.start() > first and bare - word.start() >= 6:
            yield _secret_span(word.start(), bare, _SECRET_MARKER, contextual=True)


def _pasted_logins(
    text: str, *, split: bool = False, launched: bool = True
) -> Iterator[_SecretSpan]:
    """Without `launched`, only the logins the output cutoff has always counted.
    Counting a newer one there would pull clipped text back into view."""
    if not any(flag in text for flag in _LOGIN_FLAGS):
        return
    starts = list(_LOGIN_START.finditer(text))
    ends = _LoginEnds(text, starts)

    @cache
    def around(number: int) -> str | None:
        at = starts[number].start()
        return _launch_quote(text[at - 256 : at] if at > 256 else "\n" + text[:at])

    for number, program in enumerate(starts):
        at = program.start()
        quote = _introduced(text[max(0, at - 64) : at])
        newer = quote is None and launched and around(number) is not None
        if newer:
            quote = around(number)
        # A flattened argv no longer distinguishes an operand from the
        # next program. Only add the starts the text pass could not see,
        # and read past the quote that bounds a launcher there.
        if split and newer and quote:
            quote = ""
        elif (quote is not None) == split:
            continue
        end = ends.end(number, launched=(lambda n: around(n) is not None) if launched else None)
        if quote:
            # A quoted launcher, such as a search pattern, ends at its
            # own closing quote. Words after it belong to the outer command.
            closing = (
                _closing(quote).search(text, program.end(), end)
                if launched
                else re.compile(quote[-1]).search(text, program.end(), end)
            )
            if closing:
                end = closing.start() if newer else closing.end() - 1
        words = [program[0]]
        offsets = [at]
        for token in _PASTE_TOKEN.finditer(text, program.end(), end):
            if _ends_command(token[0]):
                break
            if token[0].startswith("\\") and token[0][1:].isspace():
                continue
            offsets.append(token.start() + len(token[0]) - len(token[0].lstrip("'\"")))
            words.append(token[0].strip("'\""))
        for index, offset in _login_values(words):
            first = offsets[index] + offset
            last = offsets[index] + len(words[index])
            while first < last and text[first] in "='\"":
                first += 1
            if first >= last:
                continue
            mark = text[first - 1]
            rest = _REST_OF_QUOTE[mark].match(text, first) if mark in "'\"" else None
            # A mask already in place can cover its closing quote. The words
            # after it are not the value. Only a wider reading can meet one.
            marked = rest and not rest["close"] and _MASKED.match(text, first)
            if marked and (newer or first >= ends.original):
                continue
            yield from _login_forms(text, first, last, launched=launched)
            # Keep the old short alias as well. The closing quote can fall
            # after a client name inside the same operand, or be missing. An
            # empty pair before the value opens nothing.
            if (
                rest
                and rest.start("close") > last
                and (
                    rest["close"]
                    or (
                        launched
                        and not marked
                        and text[first - 2] != mark
                        and not (mark == "'" and _POSSESSIVE.match(text, first))
                    )
                )
            ):
                yield from _login_forms(text, first, rest.start("close"), launched=launched)


def _additional_matches(
    text: str, *, pasted: bool = True, launched: bool = True
) -> Iterator[_SecretSpan]:
    yield from _command_spans(text)
    if pasted:
        yield from _pasted_logins(text, launched=launched)
    if "--" not in text or not _FLAG_HINT.search(text):
        return
    through = bare_end = 0
    for flag in _ADDITIONAL_START.finditer(text):
        first = flag.end()
        if first < through:
            continue
        # Nested bare flags share one stop, including when the outer
        # reference was rejected. Never copy every suffix to test it.
        if first < bare_end:
            last = bare_end
        else:
            value = _NEW_VALUE.match(text, first)
            if not value:
                continue
            last = value.end()
            if text[first] in "'\"":
                first += 1
            else:
                bare_end = last
        if first < last and not _CODE_VALUE_RE.match(text[first : min(first + 512, last)]):
            through = last
            yield _secret_span(
                flag.start(), last, text[flag.start() : first] + _SECRET_MARKER, contextual=True
            )


def _add_word_masks(
    words: list[str], masked: list[str], inner: list[tuple[str, str]], *, earlier: bool = False
) -> None:
    def hide(index: int, offset: int) -> None:
        word = words[index]
        value = word[offset:]
        if not value:
            return
        bare = value.strip("'\"")
        if (
            bare
            and bare != value
            and (offset or not (index and words[index - 1] in _PRIMARY_FLAGS))
        ):
            inner.append((bare, _SECRET_MARKER))
        if bare.startswith("="):
            inner.append((bare[1:], _SECRET_MARKER))
        if ":" in bare:
            inner.append((bare.partition(":")[2], _SECRET_MARKER))
        # A pasted word keeps its shell quotes. Keep the original echo
        # candidates as well as the inner operand a shell would pass.
        operand = value.removeprefix("=")
        if control := _CONTROL_SUFFIX.match(operand):
            operand = operand[control.end() :]
        operand = operand.strip("'\"")
        if operand and operand not in (value, bare, bare.removeprefix("=")):
            inner.append((operand, _SECRET_MARKER))
        if masked[index] == word[:offset] + _SECRET_MARKER:
            return
        if masked[index] != word:
            inner.append((value, _SECRET_MARKER))
            inner.append((word, masked[index]))
            offset = min(offset, len(os.path.commonprefix([word, masked[index]])))
        masked[index] = word[:offset] + _SECRET_MARKER

    for index, word in enumerate(words):
        start = int(word.startswith(("'--", '"--')))
        if not word.startswith("--", start) or not (flag := _WORD_FLAG.match(word, start)):
            continue
        if flag.end() < len(word):
            hide(index, flag.end())
        elif index + 1 < len(words) and not (
            word.endswith("=") and (earlier or words[index + 1] == ",")
        ):
            # A pasted tab and a space collapse to the same argv boundary.
            hide(index + 1, 0)
    if not any(word.startswith(_LOGIN_FLAGS) for word in words):
        return
    start = 0
    for end in range(len(words) + 1):
        if end == len(words) or words[end] in _COMMAND_ENDS or words[end] in ("&&", "||"):
            for index, offset in _login_values(words[start:end]):
                hide(start + index, offset)
            start = end + 1


def _flag_fallbacks(text: str, source_slice: Callable[[int, int], str] | None) -> list[_SecretSpan]:
    found = []
    bare_end = 0
    for flag in _FLAG_START.finditer(text):
        control = flag["control"] or flag["short"]
        start = flag.end()
        while start < len(text) and text[start] in " \t":
            start += 1
        comma = _FLAG_COMMA.match(text, start)
        first = comma.end() if comma else start
        if first == len(text):
            continue
        # A row may have flattened the break into the space after the comma.
        if (
            comma
            and source_slice
            and _MASK_PROSE_LINE_BREAK.search(source_slice(flag.end() + 1, first))
        ):
            continue
        tags = _FLAG_TAGS.match(text, first) if control else None
        # The tag itself can be the value. Probe just one character so
        # repeated flags cannot rescan a shared run of bare text.
        if (
            tags
            and (end := tags.end()) < len(text)
            and (text[end] in "'\"" or _FLAG_BARE.match(text, end, end + 1))
        ):
            first = end
        else:
            tags = None
        quote = text[first]
        if quote in "'\"":
            first += 1
            last = first
            # Two starts with the same opening quote cannot scan past
            # one another. At most one scan per quote kind visits a byte.
            while last < len(text) and text[last] != quote:
                if _MASK_PROSE_LINE_BREAK.match(text, last):
                    break
                # safe_text has already flattened line breaks to spaces.
                if (
                    source_slice
                    and text[last] == " "
                    and _MASK_PROSE_LINE_BREAK.search(source_slice(last, last + 1))
                ):
                    break
                last += 1
            if (
                not comma
                and text.startswith(quote, last)
                and last - first <= 512
                and not re.search(r"['\"]", text[first:last])
                and not control
            ):
                continue
        elif (
            (comma or control)
            and first >= bare_end
            and (bare := _FLAG_BARE.match(text, first, first + 512))
        ):
            # Keep rejected references bounded. Repeated flags joined by
            # controls can all point into the same run.
            last = bare.end()
        else:
            continue
        if last > first and not _CODE_VALUE_RE.match(text[first:last].strip().strip("'\"")):
            if quote not in "'\"":
                if control and last == first + 512 and (tail := _FLAG_BARE.match(text, last)):
                    last = tail.end()
                # A capped comma match can end inside another flag's value.
                # Only a control match covers the whole remaining run.
                if control:
                    bare_end = last
            body = tags.start() if tags else first
            found.append(
                _secret_span(
                    flag.start(), last, text[flag.start() : body] + _SECRET_MARKER, contextual=True
                )
            )
    return found


_CURL_EXAMPLES: Final = frozenset({"admin:", "user:password", "USER:PASS"})


# The command-line forms `redact_secrets` cannot recognise because the value has
# no shape: a short password is just a word. Masked by FORM instead, for the
# check lines item 5 of the ruling `mask_words` cites asks for, widened on
# review (2026-09-24) to the flags below. These named forms and no others:
# SECURITY.md says so. Over-masking is the accepted direction: `-p` is also
# `mkdir -p`, and losing that word costs a reader nothing. The one shown form
# is pytest's `-p no:<plugin>` (see `_PYTEST_PLUGIN_OFF`).
MASK_FLAGS: Final = frozenset(
    (*_names("flag", "primary", "scalar", "extended", "npm", "broad"), *_names("npm"))
)
# Keep the previous word cursor and equals forms intact. A new flag can
# hide another flag or a URL that supplies a shorter value for the echo.
_CURSOR_FLAGS = MASK_FLAGS.difference(_names("flag", "extended"), {"--passwd"})
_CURSOR_LONG = _alternatives(
    name for name in _CURSOR_FLAGS if name.startswith("--") and not name.startswith("--_")
)
_NPM_SECRET_KEY_ENDS: Final = tuple(":" + name for name in _names("npm"))
_MASK_PASS_PREFIX: Final = (re.compile(r"^(['\"]?pass:).+$", re.DOTALL),)
# The two header names the ruling named. They mask as a bare word anywhere, which
# is what the check line has always done, and they are the only ones the prose
# path reads: a sentence that says "the Set-Cookie: header" or "password:" is not
# carrying a credential.
_MASK_HEADER_NARROW: Final = _alternatives(
    name
    for row in _CUES
    if row.kind == "header" and row.value in ("scheme", "api") and row.surfaces == "all"
    for name in row.names
)
# The wider set: the cookie and the vendor spellings a request carries
# (`DD-API-KEY`, `X-Vault-Token`, `Private-Token`, `Ocp-Apim-Subscription-Key`).
# Read only where a header is expected, after `-H`, `--header` or `extraheader=`,
# because `Cookie:` and `password:` are also ordinary words in a command or a
# sentence (`grep -n 'Authorization:' server.log` names no value).
_MASK_HEADER_WIDE: Final = (
    rf"(?:{_pattern('header', 'scheme', 'pairs')}|[\w-]*{_pattern('header', 'suffix')})"
)
_MASK_HEADER_FLAGS: Final = frozenset(_names("flag", "header"))
_MASK_HEADER_OPENERS: Final = _alternatives(
    name + ("=" if name.startswith("--") else "") for name in _MASK_HEADER_FLAGS
)
_MASK_ASSIGNMENT_NAME: Final = r"['\"]?[A-Za-z_][A-Za-z0-9_]*="
_MASK_WORD_FORMS: Final = (
    re.compile(rf"^(['\"]?{_CURSOR_LONG}=).+$", re.DOTALL),
    # `--from-literal=key=value`: kubectl's pair, the key stays.
    re.compile(rf"^(['\"]?{_pattern('flag', 'pair')}=[^=]*=).+$", re.DOTALL),
    # npm's `//registry/:_authToken=value`, `:_auth=` and `:_password=`, the bare `_auth=value`
    # and the flag spelling `--_auth=value`.
    re.compile(rf"^(['\"]?[^\s=]*{_pattern('npm')}=).+$", re.DOTALL),
    # `-pvalue` and `-Pvalue`.
    re.compile(rf"^(['\"]?{_pattern('flag', 'broad')}).+$", re.DOTALL),
    # `NAME=value`: `PGPASSWORD=...`, `--env TOKEN=...`.
    re.compile(rf"^({_MASK_ASSIGNMENT_NAME}).+$", re.DOTALL),
    # `Authorization: ...` and `X-Api-Key: ...` header values.
    re.compile(
        rf"^(['\"]?{_MASK_HEADER_NARROW}\s*:\s*)(?=[^\s'\"]|['\"][^'\"]).+$",
        re.IGNORECASE | re.DOTALL,
    ),
    # `--cookie=value`, joined.
    re.compile(rf"^(['\"]?{_pattern('flag', 'cookie')}=).+$", re.DOTALL),
)
# The forms read only where a header is expected: the word after a header flag,
# a header flag with its value joined (`--header='Cookie: a=b'`, `-H'X-Token: v'`),
# and a git `extraheader` config key in any dotted spelling.
_MASK_HEADER_VALUE_FORMS: Final = (
    re.compile(rf"^(['\"]?{_MASK_HEADER_WIDE}\s*:\s*).+$", re.IGNORECASE | re.DOTALL),
    re.compile(
        rf"^({_MASK_HEADER_OPENERS}['\"]?{_MASK_HEADER_WIDE}\s*:\s*).+$", re.IGNORECASE | re.DOTALL
    ),
    re.compile(
        rf"^(['\"]?[^\s=]*extraheader=['\"]?{_MASK_HEADER_WIDE}\s*:\s*).+$",
        re.IGNORECASE | re.DOTALL,
    ),
)
_PROSE_AUTH_END = re.compile(rf"{_AUTH_NAME}:$")
# A header name that ends its word, with the value in the words after it, as an
# unquoted `-H Authorization: Bearer ...` or a split `extraheader=AUTHORIZATION:`
# leaves it.
_MASK_HEADER_ALONE: Final = re.compile(
    rf"^['\"]?(?:{_MASK_HEADER_OPENERS}['\"]?|[^\s=]*extraheader=['\"]?)?{_MASK_HEADER_WIDE}\s*:$",
    re.IGNORECASE,
)
# Segments exclude `.` so a run of dots cannot split many ways (exponential
# backtracking on `Loading.....`). A dotted config key (`http.extraheader=`,
# `credential.helper=`) whose last component names a credential. It starts with a
# letter, so `--max-tokens=4096`, `--password-file=/x` and `--secrets-dir=...` are
# flags and not keys. A `-D` or `--` prefix is allowed because the key must hold
# a dot: `-Dspring.datasource.password=` and `--spring.datasource.password=` are
# JVM and Spring properties, and no dot-free flag reaches this pattern.
_MASK_DOTTED_KEY: Final = re.compile(
    r"^(['\"]?(?:-D|--)?[A-Za-z][\w-]*(?:\.[^\s=.]+)+=).+$", re.DOTALL
)
_MASK_DOTTED_CREDENTIAL: Final = re.compile(_pattern("assignment", "dotted") + "$", re.IGNORECASE)
# `user:password@host`, scheme optional, the password running to the LAST `@`
# in the word so one holding `/`, `@` or whitespace is masked whole: a quoted
# password with a space in it stopped `\S*` short of the `@` (DRC-4703).
# The lookbehind starts a try only at the head of a run of user characters: without it every
# offset of a long word rescanned the rest of the run, measured at 0.4 s for an 8,000-character
# word and quadratic beyond that.
_MASK_USERINFO: Final = re.compile(
    r"((?<![^\s:/@'\"])(?:[A-Za-z][A-Za-z0-9+.-]*://)?[^\s:/@'\"]+:).*@", re.DOTALL
)

# `user:password` flags, owned by the HTTP clients that take them. `-u` is also
# `git push -u origin` and `docker run -u 1000:1000`, which name no credential,
# so the flag is a password only for the program that owns it.
_MASK_HTTP_PROGRAMS: Final = frozenset(_HTTP_CLIENTS)
_MASK_USER_FLAGS: Final = frozenset(name for name in _names("flag", "login") if name != "-a")
_MASK_HTTPIE_PROGRAMS: Final = frozenset(_HTTP_CLI)
# curl takes `-u` inside a cluster of short flags (`-sSu`, `-fsSLu`).
_MASK_CURL_USER_CLUSTER: Final = re.compile(r"^-[A-Za-z]*u$")
_CURL_JOINED_USER_FLAG: Final = re.compile(r"^(?:--user=|-u)")
_MASK_COOKIE_FLAGS: Final = frozenset(_names("flag", "cookie"))
# Joined spellings of the same flags, for the HTTP clients only.
_USER_LONG = _alternatives(name for name in _MASK_USER_FLAGS if name.startswith("--"))
_MASK_HTTP_WORD_FORMS: Final = (
    # `--user=name:value`; the user name stays.
    re.compile(
        rf"^(['\"]?{_USER_LONG}=[^:]*:).+$",
        re.DOTALL,
    ),
    # `-ualice:value`, curl's joined form.
    re.compile(r"^(-u[^\s:]+:).+$", re.DOTALL),
)
# Flags that are a password only for the command that owns them: `redis-cli -a`
# is a password and `ls -a` is not.
_MASK_COMMAND_FLAGS: Final = {
    program: frozenset(row.names)
    for row in _CUES
    if row.kind == "flag" and row.value == "password" and "-p" not in row.names
    for program in row.programs
}
_MASK_COMMAND_WORD_FORMS: Final = {
    program: (re.compile(rf"^({_alternatives(sorted(flags))}).+$", re.DOTALL),)
    for program, flags in _MASK_COMMAND_FLAGS.items()
}
# `gh secret set NAME --body VALUE`: the body is a secret only under `gh secret`, since
# `gh pr create --body` is a sentence a reader wants to see.
_GH_BODY = next(row for row in _CUES if row.value == "body")
_MASK_GH_SECRET_FLAGS: Final = frozenset(_GH_BODY.names)
_BODY_LONG = _alternatives(name + "=" for name in _GH_BODY.names if name.startswith("--"))
_BODY_SHORT = _alternatives(name for name in _GH_BODY.names if len(name) == 2)
_MASK_GH_SECRET_FORM: Final = re.compile(
    rf"^({_BODY_LONG}|{_BODY_SHORT}=?).+$",
    re.DOTALL,
)
# `aws ssm put-parameter --value V`: `--value` is a secret only under that subcommand, since
# `aws cloudwatch put-metric-data --value 1` is a number a reader wants to see.
_AWS_PARAMETER = next(row for row in _CUES if row.value == "parameter")
_MASK_AWS_VALUE_FLAGS: Final = frozenset(_AWS_PARAMETER.names)
_MASK_AWS_VALUE_FORM: Final = re.compile(
    rf"^({_alternatives(_AWS_PARAMETER.names)}=).+$", re.DOTALL
)
# The openssl flags that take a `pass:value` source.
_MASK_PASS_FLAGS: Final = frozenset(_names("flag", "source"))
# The flags that take a pair, `--from-literal key=value`: the key stays and the value goes.
_MASK_PAIR_FLAGS: Final = frozenset(_names("flag", "pair"))
# Status labels have no program context. Only the short options in these groups
# also take a bare value in the same word, without an equals sign or colon.
_MASK_VALUE_FLAGS: Final = MASK_FLAGS.union(*_MASK_COMMAND_FLAGS.values(), _MASK_GH_SECRET_FLAGS)
JOINED_CREDENTIAL_FLAGS: Final = frozenset(
    flag for flag in _MASK_VALUE_FLAGS if len(flag) == 2 and flag.startswith("-")
)
CREDENTIAL_FLAGS: Final = (
    _MASK_VALUE_FLAGS
    | _MASK_COOKIE_FLAGS
    | _MASK_USER_FLAGS
    | _MASK_AWS_VALUE_FLAGS
    | _MASK_PASS_FLAGS
    | _MASK_PAIR_FLAGS
)
_DIGEST_PUBLIC_FIELDS: Final = frozenset(
    {
        "realm",
        "uri",
        "domain",
        "stale",
        "charset",
        "userhash",
        "qop",
        "nc",
        "algorithm",
    }
)
# A username still takes the normal assignment mask, without also
# scrubbing the unquoted name from every line of output.
_DIGEST_ASSIGNMENT_ONLY: Final = _DIGEST_PUBLIC_FIELDS | {"username"}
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
# The flags of the two positional-credential programs that take a value, so the
# value is not read as the name or the token.
_MASK_ARG_FLAGS: Final = {
    "vault": frozenset(
        {"-address", "-namespace", "-method", "-path", "-format", "-ca-cert", "-ca-path", "-mount"}
    ),
    "aws": frozenset(
        {
            "--profile",
            "--region",
            "--endpoint-url",
            "--output",
            "--query",
            "--ca-bundle",
            "--color",
            "--cli-read-timeout",
            "--cli-connect-timeout",
            "--cli-binary-format",
        }
    ),
    "cargo": frozenset(
        {"--registry", "--color", "--config", "--manifest-path", "--message-format"}
    ),
}
_MASK_CONFIG_SECRET: Final = re.compile(
    _alternatives(
        name
        for name in _names("assignment", "dotted", "structural")
        if name not in ("extraheader", "apikey", "api-key")
    ),
    re.IGNORECASE,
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


def _plain_words(words: list[str], at: int, program: str, *, skip_assignments: bool) -> list[int]:
    """The indexes of the words after `at` that are neither a flag nor a flag's value."""
    arg_flags = _MASK_ARG_FLAGS.get(program, frozenset())
    found: list[int] = []
    index = at + 1
    while index < len(words):
        word = words[index]
        if word.startswith("-"):
            index += 2 if word in arg_flags else 1
            continue
        if not (skip_assignments and "=" in word):
            found.append(index)
        index += 1
    return found


def _positional_credential(words: list[str], start: int, program: str) -> int:
    """The index of a credential a program takes by position, or -1.

    `vault login <token>` and `aws configure set <name> <value>`, read past the
    flags that take a value of their own, so `--profile p` is not the name.
    """
    plain = _plain_words(words, start, program, skip_assignments=program != "aws")
    if program == "vault" and plain[:1] and words[plain[0]] == "login":
        return plain[1] if len(plain) > 1 else -1
    if program == "cargo" and plain[:1] and words[plain[0]] == "login":
        return plain[1] if len(plain) > 1 else -1
    if program == "aws" and [words[i] for i in plain[:2]] == ["configure", "set"]:
        # plain[2] is the name and plain[3] its value.
        name = words[plain[2]] if len(plain) > 2 else ""
        if name and _MASK_CONFIG_SECRET.search(name) and len(plain) > 3:
            return plain[3]
    return -1


# `pytest -p no:cacheprovider` names a plugin to disable; nothing else after
# `-p` is shown, since `-p hunter2` reads the same as `-p myplugin`.
_PYTEST_PLUGIN_OFF: Final = re.compile(r"no:[A-Za-z_][A-Za-z0-9_.]*")


def _unquote_curl_word(word: str) -> str:
    return word[1:-1] if len(word) > 1 and word[0] in "'\"" and word[-1] == word[0] else word


def _curl_word_example(word: str, *, joined: bool = False) -> bool:
    if word[-1:] in {";", "`"}:
        word = word[:-1]
    word = _unquote_curl_word(word)
    if joined:
        flag = _CURL_JOINED_USER_FLAG.match(word)
        return flag is not None and _unquote_curl_word(word[flag.end() :]) in _CURL_EXAMPLES
    return word in _CURL_EXAMPLES
