"""Find a password typed in a pasted database or client login."""

from __future__ import annotations

import os
import re
from bisect import bisect_left, bisect_right
from functools import cache, lru_cache
from typing import TYPE_CHECKING, Final

from . import patterns, programs, spans
from .patterns import _BREAK_CHARS, _SECRET_MARKER
from .programs import _CONTROL_SUFFIX, _LOGIN_RULES, _MASK_RUNNERS

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from .spans import _SecretSpan


_LOGIN_FLAGS = tuple(sorted({name for row in _LOGIN_RULES.values() for name in row.names}))
_COMMAND_TOKEN = re.compile(
    rf"""[;|&{_BREAK_CHARS}]|(?:[^\s;|&'"]++|"[^"{_BREAK_CHARS}]*+"?|'[^'{_BREAK_CHARS}]*+'?)++"""
)
_COMMAND_ENDS = frozenset(";|&\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029")


_DOCKER_GLOBAL_VALUES = frozenset({"--config", "--context", "-c", "--host", "-H"})
_DOCKER_RUN_VALUES = frozenset({"--name", "--env", "-e", "--user", "-u", "-p", "--publish", "-w"})


def _login_program(words: list[str]) -> tuple[str, int]:
    start = programs._program(words, login=True)  # noqa: SLF001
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
        at = programs._after_options(words, at, _DOCKER_GLOBAL_VALUES)  # noqa: SLF001
        if at < len(words) and words[at] in ("exec", "run"):
            # Skip the container or image before considering its child.
            start = programs._after_options(words, at + 1, _DOCKER_RUN_VALUES) + 1  # noqa: SLF001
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
                yield spans._secret_span(first, last, _SECRET_MARKER, contextual=True)  # noqa: SLF001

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
_LOGIN_START = re.compile(rf"(?<![\w.-])(?:{patterns._alternatives(_LOGIN_RULES)})(?=\s)")  # noqa: SLF001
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
    yield spans._secret_span(first, last, _SECRET_MARKER, contextual=True)  # noqa: SLF001
    if not launched:
        if text[last - 1] == "." and last - first > 1:
            yield spans._secret_span(first, last - 1, _SECRET_MARKER, contextual=True)  # noqa: SLF001
        return
    # The quotes a nested shell reads are not part of the value either.
    if escaped := _ESCAPED_QUOTE.match(text, first, last):
        end = escaped.end() + len(text[escaped.end() : last].rstrip("\\'\""))
        if end > escaped.end():
            yield spans._secret_span(escaped.end(), end, _SECRET_MARKER, contextual=True)  # noqa: SLF001
    # A value three shells deep is followed by each one's closing quote.
    bare = first + len(text[first:last].rstrip("\\'\""))
    if first < bare < last and "\\" in text[bare:last]:
        yield spans._secret_span(first, bare, _SECRET_MARKER, contextual=True)  # noqa: SLF001
    # An echo can leave off the punctuation after a value, or after one word
    # of a quoted value. Short words would scrub ordinary output.
    for word in _PUNCTUATED.finditer(text, first, last):
        bare = word.start() + len(word[0].rstrip(".,;:!?)`"))
        if bare == word.end():
            continue
        if word.end() == last and bare > first:
            yield spans._secret_span(first, bare, _SECRET_MARKER, contextual=True)  # noqa: SLF001
        if word.start() > first and bare - word.start() >= 6:
            yield spans._secret_span(word.start(), bare, _SECRET_MARKER, contextual=True)  # noqa: SLF001


_QUOTE_MARK = re.compile(r"""\\?['"]|\\.|[\r\n]""", re.DOTALL)
# What can follow the quote that closes an option.
_OPTION_END = re.compile(r"[\s;&|()<>`]|$")


def _open_quote_logins(text: str, found: Iterable[_SecretSpan]) -> Iterator[str]:
    """What each login found holds before the option around it closes. A login whose own quote was
    left open runs on over that option's closing quote, and output repeats only the part before it.
    """
    widest: dict[int, int] = {}
    for span in found:
        first = span.body_first
        if first and text[first - 1] in "'\"":
            widest[first] = max(span.body_last, widest.get(first, 0))
    if not widest:
        return
    # One pass finds the quote open around each login, every quote, and those that can close an
    # option, so logins that share the rest of a line do not each read it.
    around: dict[int, str] = {}
    quotes: dict[str, list[int]] = {"'": [], '"': []}
    closing: dict[tuple[str, bool], list[int]] = {}
    mark = ""
    for token in _QUOTE_MARK.finditer(text):
        quote, end = token[0][-1], token.end()
        if quote in "\r\n":
            mark = mark if len(token[0]) > 1 else ""
        elif quote in quotes:
            around[end] = mark
            quotes[quote].append(end - 1)
            escaped = len(token[0]) > 1
            if _OPTION_END.match(text, end):
                closing.setdefault((quote, False), []).append(token.start())
                if not escaped:
                    closing.setdefault((quote, True), []).append(token.start())
            if mark == quote and not (escaped and quote == '"'):
                mark = ""
            elif not mark and not escaped:
                mark = quote
    for first, last in widest.items():
        own = text[first - 1]
        outer = "'" if own == '"' else '"'
        at = bisect_left(quotes[own], first)
        closed = at < len(quotes[own]) and quotes[own][at] <= last
        # When the login's own quote closes, the other kind belongs to the login unless it was
        # open before it.
        if closed and around.get(first) != outer:
            continue
        ends = closing.get((outer, closed), [])
        at = bisect_right(ends, first)
        if at < len(ends) and ends[at] < last:
            for form in _login_forms(text, first, ends[at], launched=True):
                yield text[form.body_first : form.body_last]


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
