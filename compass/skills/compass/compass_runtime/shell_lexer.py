"""Reading a Bash command: its segments and redirects, and the masked line a page shows."""

from __future__ import annotations

import os
import re
import shlex
from typing import NamedTuple

from . import command_reads
from .redaction import recognition
from .redaction import rows as redaction_rows
from .redaction import words as redaction_words

TOOL_REPORT_LINE_CHARS = 120
_ASSIGNMENT_RE = command_reads.ASSIGNMENT_RE
_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PYTHON_RE = re.compile(r"^python(?:\d+(?:\.\d+)?)?$")

_REDIRECT_RE = re.compile(r"^(?:\d*>&\d+|&>.*|\d*>>?.+|<.+)$")
# What a substituted command, and a here-string's stdin word, publish instead
# of their text (the parser's ruling is cited on `_ShellLexer`).
_SUBSTITUTED = "$(…)"
_ARITHMETIC = "$((…))"
_WITHHELD = "…"
# An arithmetic body holding a substitution: read as a change, never parsed.
_UNREAD_BODY = "\0"
_NESTING_CAP = 32
_REDIRECTION_RE = re.compile(
    r"(?:\d+|\{[A-Za-z_][A-Za-z0-9_]*\})?(?P<op>&>>|&>|<<<|<<-|<<|<&|<>|>>|>&|>\||<|>)"
)
_BRACE_EXPANSION_RE = re.compile(r"\{[^{}]*(?:,|\.\.)[^{}]*\}")
_CASE_WORD_RE = re.compile(r"(?:case|esac)(?=[\s;|&()]|$)")
_COMMAND_STARTS = frozenset(" \t\n;(|&")
_ANSI_C_ESCAPES = {
    "a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r",
    "t": "\t", "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?",
}  # fmt: skip
_ANSI_C_WIDTHS = {"x": 2, "u": 4, "U": 8}
_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
_OCTAL_DIGITS = frozenset("01234567")
# Also used by the offline command coverage report.
_READ_ONLY_WORDS = command_reads.READ_ONLY_WORDS
_READ_ONLY_PAIRS = command_reads.READ_ONLY_PAIRS
_READ_ONLY_TRIPLES = command_reads.READ_ONLY_TRIPLES
# Words that write nothing: the loop and test keywords, and the commands a loop condition or a
# polling loop's counter uses. `for`'s own header is `_for_header`.
# An arithmetic command `((i++))` only sets a shell variable; a redirect on it is still read
# as a write, and a substitution inside it is read on its own.
_LOOP_WORDS = frozenset(
    {"sleep", "seq", "true", "false", ":", "break", "continue", "test", "[", "[[", _ARITHMETIC}
)
# At a command's start the shell reads these as syntax, not as a program: they are dropped so
# the command after them is read as itself, as `then` always was. `!` negates the exit status,
# which `_Part.syntax` keeps so a negated check is never read as a pass.
_SYNTAX_WORDS = frozenset(
    {"{", "}", "if", "then", "else", "elif", "fi", "do", "done", "while", "until", "!"}
)
# A device that stores nothing, whichever operator writes to it (review W5).
_HARMLESS_DEVICE_RE = re.compile(r"^/dev/(?:null|stdout|stderr|tty|fd/\d+)$")
_CD_OPTION_RE = re.compile(r"^-[LPe@]+$")
# A written redirection's operator, its optional descriptor first, and the
# target word after it.
_WRITE_OPERATORS = frozenset({"&>>", "&>", ">>", ">&", ">|", "<>", ">"})


class _Unbalanced(Exception):  # noqa: N818 - a parse outcome, not an error the caller reports
    """An unterminated quote, substitution or backtick, a redirection with no
    target, or nesting past the cap: the call is read as not run."""


class _TooDeep(_Unbalanced):
    """Nesting past the cap. A subclass so a backtick body that is merely
    unbalanced can be told apart from one that is too deep: the first keeps its
    old reading, the second refuses the call."""


class _Redirect(NamedTuple):
    # Quoting belongs to the target, never to the operator. Joining them
    # made `> '&1'` indistinguishable from `>&1` (DRC-4725).
    operator: str
    target: str
    kind: str


class _Heredoc(NamedTuple):
    delimiter: str
    strip: bool
    expand: bool
    # The declaring segment's list survives the newline that resets the lexer.
    bodies: list[str]


class _Segment(NamedTuple):
    words: list[str]
    joiner: str
    # Redirections, kept out of `words` because the shell strips them before
    # argv is built: `--password 2>&1 value` reaches the program as a flag and
    # its value side by side, and masking must see them that way.
    redirects: list[_Redirect]
    # The command text of each substitution in the segment, read afterwards
    # with the same rules, since whatever it runs runs whether or not the
    # segment is a check.
    bodies: list[str]
    # Subshells a `(` at command position opened before this segment, and
    # closed after it (DRC-4724).
    opens: int = 0
    closes: int = 0
    # Redirections after a `)`, which the outer shell opens where the group
    # started: each with the index of the segment that opened it (review W3).
    outer: tuple[tuple[_Redirect, int], ...] = ()
    syntax: tuple[str, ...] = ()


class _ShellLexer:
    """One shell line read once, the way the shell reads it, into segments of
    decoded words: what the program receives, which is what masking reads.

    It replaced a token regex, a line-based heredoc strip and `shlex`, whose
    fallback split an unterminated value on spaces and published its tail
    (DRC-4703). Quotes, `$'…'` escapes, `\\`-newline continuations,
    redirections, heredocs (only as an unquoted operator, any delimiter),
    parameter expansions and nested substitutions are read here and nowhere
    else. Anything it cannot read raises `_Unbalanced`.
    [DEC-23](docs/design-reading-a-session.md#amended-2026-09-25-one-parser-reads-the-line-shell-wrappers-and-unbalanced-quoting)
    """

    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0
        self.heredocs: list[_Heredoc] = []
        self.redirects: list[_Redirect] = []
        self.bodies: list[str] = []
        self.depth = 0
        # One entry per open parenthesis: the index of the segment a subshell
        # opened at, or None where it opened none.
        self.parens: list[int | None] = []
        self.opens = self.closes = 0
        self.outer: list[tuple[_Redirect, int]] = []
        self.group: int | None = None
        self.syntax: list[str] = []
        self.cases: list[str] = []
        self.literal = False
        self.expanded = False

    def _at(self, offset: int = 0) -> str:
        index = self.pos + offset
        return self.text[index] if index < len(self.text) else ""

    def segments(self) -> list[_Segment]:
        if "\x00" in self.text:
            # No shell passes a NUL in a command line; nothing here can be read.
            raise _Unbalanced
        found: list[_Segment] = []
        words: list[str] = []
        # `--{x,password} value` expands to `--x --password value`, so the
        # word after a withheld brace word may be a named form's value.
        hide_next = False
        while self.pos < len(self.text):
            if _before_loop_arithmetic(words) and self.text.startswith("((", self.pos):
                # An arithmetic command, or the C-style `for ((init; test; step))` header,
                # whose semicolons are not separators: `<<` in it is a shift, not a heredoc.
                self.pos += 1
                self._skip_group(arithmetic=True)
                words.append(_ARITHMETIC)
                continue
            if self._parenthesis(words, found) or self._skip_space() or self._pattern_alternative():
                continue
            joiner = self._joiner() or self._do_after_header(words)
            if joiner is None:
                redirect = self._redirection()
                if redirect is None:
                    hide_next = self._add_word(words, hide_next=hide_next)
                else:
                    self._add_redirect(redirect)
                continue
            if words or self.redirects or self.bodies or self.syntax:
                found.append(self._segment(words, joiner))
                # An open before an empty segment waits for the next one.
                self.opens = self.closes = 0
            words, self.redirects, self.bodies, hide_next = [], [], [], False
            self.outer, self.group = [], None
            self.syntax = []
            if joiner == "\n":
                self._skip_bodies(self.heredocs)
                self.heredocs = []
        if words or self.redirects or self.bodies or self.syntax:
            found.append(self._segment(words, ""))
        return found

    def _do_after_header(self, words: list[str]) -> str | None:
        """A `;` that was never typed: `for i do` and `for ((...)) do` need no separator, so
        the `do` ends the header. It is left unread and then parses as the syntax word it is."""
        if not _bare_for_header(words) or not self.text.startswith("do", self.pos):
            return None
        after = self._at(2)
        return ";" if after == "" or after.isspace() or after == ";" else None

    def _add_word(self, words: list[str], *, hide_next: bool) -> bool:
        start = self.pos
        self.expanded = False
        word = self._word()
        literal = self.text[start : self.pos] == word
        if not self._syntax_word(word, literal=literal, words=words):
            value = _WITHHELD if hide_next else word
            words.append(
                command_reads.ExpandedWord(value) if self.expanded or value == _WITHHELD else value
            )
        return word == _WITHHELD

    def _add_redirect(self, redirect: _Redirect) -> None:
        self.redirects.append(redirect)
        if self.group is not None:
            self.outer.append((redirect, self.group))

    def _segment(self, words: list[str], joiner: str) -> _Segment:
        return _Segment(
            words,
            joiner,
            self.redirects,
            self.bodies,
            self.opens,
            self.closes,
            tuple(self.outer),
            tuple(self.syntax),
        )

    def _syntax_word(self, word: str, *, literal: bool, words: list[str]) -> bool:
        if not literal:
            return False
        if not words and word in _SYNTAX_WORDS:
            self.syntax.append(word)
            return True
        if not words and word == "case":
            self.cases.append("selector")
            self.syntax.append("case")
        elif self.cases and self.cases[-1] == "selector" and word == "in" and len(words) >= 2:
            self.cases[-1] = "pattern"
        elif not words and self.cases and word == "esac":
            self.cases.pop()
            self.syntax.append("esac")
        return False

    def _pattern_alternative(self) -> bool:
        if self.cases and self.cases[-1] == "pattern" and self._at() == "|":
            self.pos += 1
            return True
        return False

    def _parenthesis(self, words: list[str], found: list[_Segment]) -> bool:
        """A subshell's `(` or `)`, consumed and counted on its segment (DRC-4724).

        Only a `(` at command position opens one: `f()` and `a=(1 2)` open
        nothing, and a `)` that matches no `(`, such as a `case` arm's,
        closes nothing.
        """
        char = self._at()
        if char in "()" and char and self.cases and self.cases[-1] == "pattern":
            if char == ")":
                self.cases[-1] = "body"
                # A pattern's close starts its command, not the enclosing
                # subshell's end. Retain the selector as a separate opaque
                # part so it cannot establish that an arm's check ran.
                found.append(self._segment(list(words), ";"))
                words.clear()
                self.redirects, self.bodies, self.syntax, self.outer = [], [], [], []
                self.syntax.append("case-arm")
                self.opens = self.closes = 0
                self.group = None
            self.pos += 1
            return True
        if char == "(":
            prefix = words not in ([], ["time"], ["time", "-p"])
            self.parens.append(None if prefix or self.redirects else len(found))
            self.opens += self.parens[-1] is not None
        elif char == ")":
            opened = self.parens.pop() if self.parens else None
            if opened is not None:
                if words or self.redirects or self.bodies or self.syntax:
                    self.closes += 1
                    self.group = opened
                elif self.opens:
                    self.opens -= 1  # `( )`: nothing ran inside it
                elif found:
                    # `(pytest; )`: the close follows the joiner.
                    found[-1] = found[-1]._replace(closes=found[-1].closes + 1)
        else:
            return False
        self.pos += 1
        return True

    def _skip_space(self) -> bool:
        """Blanks, a backslash-newline, a lone backslash at the very end (bash
        passes no argument for it), and a comment at a word start."""
        char, after = self._at(), self._at(1)
        if char in (" ", "\t") or (char == "\\" and after in ("\n", "")):
            self.pos += 2 if char == "\\" else 1
        elif char == "#":
            end = self.text.find("\n", self.pos)
            self.pos = len(self.text) if end == -1 else end
        else:
            return False
        return True

    def _joiner(self) -> str | None:
        """`&&`, `||`, `;`, `|`, a newline or a background `&`, consumed; None
        when the next thing is a word. `&>` is a redirect, and `|&` pipes."""
        char, after = self._at(), self._at(1)
        if char == "\n":
            self.pos += 1
            return "\n"
        if char == ";":
            # `;;` and `;&` end a case arm; they join like `;`.
            if after in (";", "&") and self.cases:
                self.cases[-1] = "pattern"
            self.pos += 1
            while self._at() and self._at() in ";&":
                self.pos += 1
            return ";"
        if char == "|":
            self.pos += 2 if after in ("|", "&") else 1
            return "||" if after == "|" else "|"
        if char == "&" and after != ">":
            self.pos += 2 if after == "&" else 1
            return "&&" if after == "&" else "&"
        return None

    def _skip_blanks(self) -> None:
        while self._at() in (" ", "\t") and self._at():
            self.pos += 1

    def _target(self, *, literal: bool = False) -> str:
        """The word a redirection or heredoc operator takes; a missing one is a
        syntax error."""
        self._skip_blanks()
        substitution = self._at() in ("<", ">") and self._at(1) == "("
        if self._at() in ("", "\n", ";", "|", "&", "(", ")", "<", ">") and not substitution:
            raise _Unbalanced
        previous, self.literal = self.literal, literal
        try:
            return self._word()
        finally:
            self.literal = previous

    def _redirection(self) -> _Redirect | None:
        """A redirection with its optional descriptor and its target, consumed
        and returned as one token (`2>&1`, `>out`, `<<EOF`, `<<<…`); None when
        the next thing is a word. A descriptor counts only as a whole word:
        `a2>f` is the word `a2` and the redirection `>f`."""
        match = _REDIRECTION_RE.match(self.text, self.pos)
        if match is None or self._process_substitution(match):
            return None
        operator = match.group()
        self.pos = match.end()
        if operator.endswith("<<<"):
            self._target()  # stdin data: never published, though it is still read
            return _Redirect(operator, "…", match.group("op"))
        if operator.endswith(("<<", "<<-")):
            pending = self._heredoc_target(operator.endswith("-"))
            self.heredocs.append(pending)
            return _Redirect(operator, pending.delimiter, match.group("op"))
        return _Redirect(operator, self._target(), match.group("op"))

    def _process_substitution(self, match: re.Match[str]) -> bool:
        """`<(…)` and `>(…)` are words, not redirections."""
        bare = match.group("op") in ("<", ">")
        return bare and self.text[match.end() : match.end() + 1] == "("

    def _heredoc_target(self, strip: bool) -> _Heredoc:
        self._skip_blanks()
        start = self.pos
        delimiter = self._target(literal=True)
        raw = self.text[start : self.pos].replace("\\\n", "")
        return _Heredoc(delimiter, strip, not any(c in raw for c in "'\"\\"), self.bodies)

    def _heredoc(self, pending: list[_Heredoc]) -> None:
        """A heredoc operator inside a substitution, and its delimiter word."""
        self.pos += 2
        strip = self._at() == "-"
        self.pos += strip
        pending.append(self._heredoc_target(strip))

    def _skip_bodies(self, pending: list[_Heredoc], *, nested: bool = False) -> None:
        """Each pending heredoc body in order, a line equal to its delimiter
        closing it; an unclosed one runs to the end, as bash reads it."""
        for here in pending:
            body: list[str] = []
            while self.pos < len(self.text):
                line = self._heredoc_line()
                physical = [line]
                logical = line.lstrip("\t") if here.strip else line
                # Unquoted backslash-newline removal precedes delimiter
                # matching; an escaped backslash keeps the physical newline.
                while (
                    here.expand
                    and (len(logical) - len(logical.rstrip("\\"))) % 2
                    and self.pos < len(self.text)
                ):
                    line = self._heredoc_line()
                    physical.append(line)
                    logical = logical[:-1] + (line.lstrip("\t") if here.strip else line)
                if logical == here.delimiter:
                    break
                body.extend(physical)
            if here.expand:
                expanded = self._heredoc_expansions("\n".join(body))
                if not nested:
                    here.bodies.extend(expanded)

    def _heredoc_line(self) -> str:
        end = self.text.find("\n", self.pos)
        line = self.text[self.pos : len(self.text) if end == -1 else end]
        self.pos = len(self.text) if end == -1 else end + 1
        return line

    def _word(self) -> str:
        out: list[str] = []
        # The word with every quoted or expanded part blanked, for the one
        # rule that reads unquoted text alone: brace expansion.
        bare: list[str] = []
        start = self.pos
        while self.pos < len(self.text):
            char, after = self._at(), self._at(1)
            if char in " \t\n;()|&" or (char in "<>" and after != "("):
                break
            if char in "*?[~`" or (char == "$" and after != "'") or (char in "<>" and after == "("):
                self.expanded = True
            part = self._expansion(char, after)
            if part is None:
                part = char
                self.pos += 1
                bare.append(char)
            else:
                bare.append("_")
            out.append(part)
        if self.pos == start:
            self.pos += 1
        if not self.literal and _BRACE_EXPANSION_RE.search("".join(bare)):
            # `{--password=,x}value` becomes `--password=value` and `xvalue`,
            # and `AKIA{…,}` a whole key: the words are unknown, so withheld.
            return _WITHHELD
        return "".join(out)

    def _expansion(self, char: str, after: str) -> str | None:
        """A quoted, escaped or substituted part of a word, decoded and
        consumed; None for a plain character."""
        if char == "\\":
            self.pos += 2
            return after if after != "\n" else ""
        if char == "'" or (char == "$" and after == "'"):
            return self._single_quoted(ansi=char == "$")
        if char == '"' or (char == "$" and after == '"'):
            self.pos += 1 if char == '"' else 2
            return self._double_quoted()
        if not self.literal and char == "$" and after == "{":
            return self._braced()
        if not self.literal and ((char in "$<>" and after == "(") or char == "`"):
            return self._substitution()
        return None

    def _single_quoted(self, *, ansi: bool) -> str:
        if ansi:
            self.pos += 2
            return self._ansi_c()
        end = self.text.find("'", self.pos + 1)
        if end == -1:
            raise _Unbalanced
        part, self.pos = self.text[self.pos + 1 : end], end + 1
        return part

    def _substitution(self) -> str:
        """`$(…)`, `$((…))`, `<(…)`, `>(…)` or a backtick run, from its opening
        mark: its body is kept for reading, and the word shows `$(…)`."""
        if self._at() == "`":
            self.pos += 1
            self.bodies.append(self._backtick_body())
            return _SUBSTITUTED
        arithmetic = self.text.startswith("$((", self.pos)
        self.pos += 2
        start = self.pos
        # The containing body is parsed below. Collecting its nested bodies
        # here as well makes later effect/masking reads grow exponentially.
        previous, self.bodies = self.bodies, []
        try:
            self._skip_group(arithmetic=arithmetic)
            nested = self.bodies
        finally:
            self.bodies = previous
        body = self.text[start : self.pos - 1]
        if not arithmetic:
            self.bodies.append(body)
            return _SUBSTITUTED
        # Arithmetic effects stay unknown, while its actual executable
        # substitutions still supply private named values to tail masking.
        self.bodies.extend(nested)
        if "$(" in body or "`" in body:
            self.bodies.append(_UNREAD_BODY)
        return _ARITHMETIC

    def _double_quoted(self) -> str:
        out: list[str] = []
        while True:
            char, after = self._at(), self._at(1)
            if char in ("$", "`"):
                self.expanded = True
            if not char:
                raise _Unbalanced
            if char == '"':
                self.pos += 1
                return "".join(out)
            if char == "\\" and after in ('"', "\\", "$", "`", "\n"):
                out.append("" if after == "\n" else after)
                self.pos += 2
            elif not self.literal and char == "$" and after == "{":
                out.append(self._braced())
            elif not self.literal and ((char == "$" and after == "(") or char == "`"):
                out.append(self._substitution())
            else:
                out.append(char)
                self.pos += 1

    def _ansi_c(self) -> str:
        """A `$'…'` string decoded with bash's escapes, so `\\x41KIA…` reaches
        shape redaction as the key it is. A decoded NUL ends the string, as it
        ends the C string the program receives."""
        out: list[str] = []
        ended = False
        while True:
            char = self._at()
            if not char:
                raise _Unbalanced
            if char == "'":
                self.pos += 1
                return "".join(out)
            if char == "\\":
                piece = self._ansi_escape()
            else:
                piece = char
                self.pos += 1
            ended = ended or piece == "\x00"
            if not ended:
                out.append(piece)

    def _ansi_escape(self) -> str:
        after = self._at(1)
        if not after:
            raise _Unbalanced
        if after in _ANSI_C_ESCAPES:
            self.pos += 2
            return _ANSI_C_ESCAPES[after]
        if after in _ANSI_C_WIDTHS:
            digits = self._run(self.pos + 2, _HEX_DIGITS, _ANSI_C_WIDTHS[after])
            self.pos += 2 + len(digits)
            if not digits:
                return "\\" + after
            code = int(digits, 16)
            return chr(code) if code <= 0x10FFFF and not 0xD800 <= code <= 0xDFFF else ""
        if after in _OCTAL_DIGITS:
            digits = self._run(self.pos + 1, _OCTAL_DIGITS, 3)
            self.pos += 1 + len(digits)
            return chr(int(digits, 8) & 0xFF)
        if after == "c" and self._at(2):
            self.pos += 3
            return chr(ord(self.text[self.pos - 1]) & 0x1F)
        self.pos += 2
        return "\\" + after

    def _run(self, start: int, allowed: frozenset[str], width: int) -> str:
        end = start
        while end < len(self.text) and end - start < width and self.text[end] in allowed:
            end += 1
        return self.text[start:end]

    def _nest(self) -> None:
        # Measured: 400 nested `"$(` overflowed Python's stack at four frames a
        # level. Deeper than any command a person or an agent writes. A backtick
        # run counts as one level too: docs/design-reading-a-session.md.
        self.depth += 1
        if self.depth > _NESTING_CAP:
            raise _TooDeep

    def _braced(self) -> str:
        """`${…}`, kept as written, read atomically: a quoted `}` or a `)` in it
        closes nothing, and a substitution in it is still read."""
        self._nest()
        start, depth = self.pos, 1
        self.pos += 2
        while depth:
            char, after = self._at(), self._at(1)
            if not char:
                raise _Unbalanced
            if (char == "$" and after == "(") or char == "`":
                self._substitution()
            elif char == "$" and after == "{":
                self._braced()
            elif not self._skip_quoted(char):
                depth += {"{": 1, "}": -1}.get(char, 0)
                self.pos += 1
        self.depth -= 1
        return self.text[start : self.pos]

    def _backtick_body(self) -> str:
        """A backtick run from just past its opening mark: one nesting level, its
        body unescaped and lexed here at the carried depth.

        The body is read again on its own, from depth 0, so without this the
        first lexer never saw inside and each run restarted the count: 16
        repetitions of 32 levels and a run overflowed the stack. The count is
        checked here for substitution and backtick hops (a `-c` wrapper body is
        still read by a fresh lexer); an unbalanced body keeps the reading it
        always had.
        """
        start = self.pos
        self._skip_backticks()
        body = re.sub(r"\\([\\`$])", r"\1", self.text[start : self.pos - 1])
        self._nest()
        inner = _ShellLexer(body)
        inner.depth = self.depth
        try:
            inner.segments()
        except _TooDeep:
            raise
        except _Unbalanced:
            pass
        self.depth -= 1
        return body

    def _skip_backticks(self) -> None:
        while True:
            char = self._at()
            if not char:
                raise _Unbalanced
            self.pos += 2 if char == "\\" else 1
            if char == "`":
                return

    def _skip_group(self, *, arithmetic: bool = False) -> None:
        """A `$(…)`, `<(…)`, `>(…)` or arithmetic body, to its matching
        parenthesis, with quotes, parameter expansions, comments, heredocs and
        `case` patterns read as the shell reads them: a commit message written
        through `$(cat <<'EOF' … EOF)` holds apostrophes, and a `case` arm's
        `)` closes nothing."""
        self._nest()
        depth, previous, cases = 1, "(", 0
        pending: list[_Heredoc] = []
        while depth:
            char, after = self._at(), self._at(1)
            if not char:
                raise _Unbalanced
            if char == "$" and after == "{":
                self._braced()
            elif arithmetic and ((char == "$" and after == "(") or char == "`"):
                self._substitution()
            elif not arithmetic and char in "$<>" and after == "(":
                # DRC-4754: an unquoted level nests as a quoted one does. Counted by the
                # parenthesis alone it never reached the cap, and each body was then read again
                # from depth 0.
                self._substitution()
            # Arithmetic executes nested commands between single quote
            # characters before rejecting the resulting expression.
            elif (not arithmetic or char != "'") and self._skip_quoted(char):
                pass
            elif arithmetic:
                depth += {"(": 1, ")": -1}.get(char, 0)
                self.pos += 1
            elif previous in _COMMAND_STARTS and (word := _CASE_WORD_RE.match(self.text, self.pos)):
                cases += 1 if word.group() == "case" else -min(cases, 1)
                self.pos = word.end()
            else:
                self._skip_group_char(char, after, previous, pending)
                if char in "()" and not cases:
                    depth += 1 if char == "(" else -1
            previous = char
        self.depth -= 1

    def _skip_group_char(
        self, char: str, after: str, previous: str, pending: list[_Heredoc]
    ) -> None:
        if char == "#" and previous in _COMMAND_STARTS:
            end = self.text.find("\n", self.pos)
            self.pos = len(self.text) if end == -1 else end
        elif self.text.startswith("<<<", self.pos):
            self.pos += 3
        elif char == "<" and after == "<":
            self._heredoc(pending)
        elif char == "\n":
            self.pos += 1
            self._skip_bodies(pending, nested=True)
            pending.clear()
        else:
            self.pos += 1

    def _heredoc_expansions(self, body: str) -> list[str]:
        """Only substitutions execute here; quotes and literal lines are data.

        Retain the depth bound across a heredoc inside a substitution. The
        containing substitution is read later on its own, so nested bodies
        validate here without also being added to its parent's effect list.
        """
        logical = re.sub(r"(?<!\\)((?:\\\\)*)\\\n", r"\1", body)
        lexer = _ShellLexer(logical)
        lexer.depth = self.depth
        while lexer.pos < len(lexer.text):
            char, after = lexer._at(), lexer._at(1)
            if char == "\\" and after in ("$", "`", "\\"):
                lexer.pos += 2
            elif (char == "$" and after == "(") or char == "`":
                lexer._substitution()
            else:
                lexer.pos += 1
        return lexer.bodies

    def _skip_quoted(self, char: str) -> bool:
        """An escape, a quoted string or a backtick run inside a group, skipped."""
        if char == "\\":
            self.pos += 2
        elif char == "'":
            end = self.text.find("'", self.pos + 1)
            if end == -1:
                raise _Unbalanced
            self.pos = end + 1
        elif char == '"':
            self.pos += 1
            self._double_quoted()
        elif char == "`":
            self.pos += 1
            self._backtick_body()
        else:
            return False
        return True


def _backgrounds(joiners: list[str]) -> list[bool]:
    """`&` sends the whole and-or list before it to the background, back to the
    previous `;`, newline or `&` (verifier, 2026-09-24)."""
    found, ended = [], False
    for joiner in reversed(joiners):
        if joiner in ("", ";", "\n", "&"):
            ended = joiner == "&"
        found.append(ended)
    return found[::-1]


def _harmless_redirect(redirect: _Redirect) -> bool:
    if redirect.kind == ">&" and (redirect.target.isdigit() or redirect.target == "-"):
        return True
    return redirect.kind in _WRITE_OPERATORS and bool(
        _HARMLESS_DEVICE_RE.fullmatch(redirect.target)
    )


def _writes_a_file(redirects: list[_Redirect]) -> bool:
    """A `>` into anything but `/dev/null` or another descriptor."""
    return any(r.kind in _WRITE_OPERATORS and not _harmless_redirect(r) for r in redirects)


def _file_targets(redirects: list[_Redirect]) -> list[str]:
    """The target word of each redirection into a file, as written.

    `>&-` and `>&2` name a descriptor, not a file.
    """
    return [r.target for r in redirects if r.kind in _WRITE_OPERATORS and not _harmless_redirect(r)]


def _placeable(target: str) -> bool:
    """Whether a redirection's target is a path as written: an expansion, a
    substitution, `~` or a withheld word is decided by the shell at run time."""
    return (
        bool(target)
        and not target.startswith("~")
        and not any(mark in target for mark in ("$", "`", _WITHHELD))
    )


def _output_redirected(redirects: list[_Redirect], words: list[str]) -> bool:
    return _writes_a_file(redirects) or (
        command_reads.lookup_words(words)[0] == "jq"
        and any(r.kind in _WRITE_OPERATORS for r in redirects)
    )


def _reads_only(redirects: list[_Redirect], words: list[str], *, check: bool = False) -> bool:
    """Whether one segment is on the closed read-only list.

    A redirect into a file writes something the list does not name (review,
    2026-09-24); a substitution is read on its own, by `_body_facts`.
    """
    if _output_redirected(redirects, words):
        return False
    return (
        _for_header(words)
        or words[0] in _LOOP_WORDS
        or command_reads.read_only_command(words, check=check)
    )


# `time -p for ((…))` is the longest header that can precede a `do` without a separator.
_LOOP_HEADER_WORDS = 4


def _time_less(words: list[str]) -> list[str]:
    """The words without a leading `time` or `time -p`, which time the loop and run nothing."""
    if words[:2] == ["time", "-p"]:
        return words[2:]
    return words[1:] if words[:1] == ["time"] else words


def _before_loop_arithmetic(words: list[str]) -> bool:
    """Where a `((` starts an arithmetic command or a C-style `for` header."""
    # The length guard keeps the lexer linear: this runs once per character on a long
    # word list, and `_time_less` copies it.
    return not words or (len(words) <= _LOOP_HEADER_WORDS and _time_less(words) == ["for"])


def _bare_for_header(words: list[str]) -> bool:
    """`for NAME` and `for ((…))` with no `in`: the forms whose `do` may follow without a `;`."""
    if len(words) > _LOOP_HEADER_WORDS:
        return False
    header = _time_less(words)
    return header[:1] == ["for"] and (
        header[1:] == [_ARITHMETIC] or (len(header) == 2 and _NAME_RE.match(header[1]) is not None)
    )


def _for_header(words: list[str]) -> bool:
    """`for NAME in WORDS`, bare `for NAME` and C-style `for ((…))`: each assigns a variable
    and runs nothing itself. A substitution in the word list is read on its own, by
    `_body_facts`."""
    words = _time_less(words)
    if words[:1] != ["for"]:
        return False
    if words[1:] == [_ARITHMETIC]:
        return True
    if len(words) == 2:
        return _NAME_RE.match(words[1]) is not None
    return len(words) >= 3 and words[2] == "in"


def _is_pytest(words: list[str]) -> bool:
    if not words:
        return False
    if os.path.basename(words[0]) in ("pytest", "py.test"):
        return True
    return bool(_PYTHON_RE.match(os.path.basename(words[0]))) and words[1:3] == ["-m", "pytest"]


def _title_words(
    words: list[str], raw: tuple[str, ...], *, results: recognition.Redactions, expanded: bool
) -> list[str]:
    pytest = _is_pytest(words)
    masked = redaction_words._base_words(  # noqa: SLF001
        words, pytest=pytest, expanded=expanded, results=results
    )
    # A launcher option can look like a program once the prefix is gone.
    # Keep the raw mask on the unchanged suffix without undoing the inner mask.
    if words and len(raw) > len(words) and raw[-len(words) :] == tuple(words):
        outer = redaction_words._base_words(  # noqa: SLF001
            list(raw), pytest=pytest, expanded=expanded, results=results
        )[-len(words) :]
        # A launcher flag like command -p can mask the program itself as a password.
        for i in range(1, len(words)):
            if masked[i] == words[i]:
                masked[i] = outer[i]
    return masked


def _check_line(
    words: list[str], raw: tuple[str, ...] = (), *, results: recognition.Redactions | None = None
) -> str:
    """The runner form and the rest of its own segment, masked, redacted, clipped.

    Its own segment only, never the rest of the shell line (owner, 2026-09-24).
    Each word is masked before the words are joined and re-quoted.
    """
    return _render_line(words, raw, results=results)


def _render_line(
    words: list[str],
    raw: tuple[str, ...] = (),
    *,
    opaque: bool = False,
    results: recognition.Redactions | None = None,
) -> str:
    results = results or recognition.Redactions()

    def joined(expanded: bool, results: recognition.Redactions) -> list[str]:
        masked = _title_words(words, raw, expanded=expanded, results=results)
        if opaque:
            masked = _hide_scripts(words, masked, expanded=expanded, results=results)
        return [shlex.quote(word) if re.search(r"\s", word) else word for word in masked]

    distinct = any("-" in word for word in words) or raw
    after = joined(True, results)
    before = joined(False, results) if distinct else after
    # The inner command, launcher and quoted scripts have all been read.
    # Without a new join their earlier renderings are identical.
    earlier = None
    if results.has_joins:
        old_after = joined(True, results.earlier)
        old_before = joined(False, results.earlier) if distinct else old_after
        earlier = (old_before, old_after)
    bounded = redaction_rows.redact_title(
        before, after, TOOL_REPORT_LINE_CHARS, results=results, earlier=earlier
    )
    line = redaction_rows._base_text(bounded, len(bounded), results=results)  # noqa: SLF001
    return redaction_rows.HEADERS.cover(line, raw or words)


# What a word holding whitespace is shown as when it is a script or argument list the masking
# cannot read word by word. It is never a part of the value: a half-shown secret is a leak.
_OPAQUE_WORD = "…"


# A word with no quote or backslash splits on these exactly as `shlex.split` does: it treats no
# other character as whitespace, not a vertical tab, NBSP or U+2028 (none of 200,000 random words
# differed). shlex builds each token a character at a time: 0.68 s for a 200,000-character token.
_SHELL_QUOTING = re.compile(r"['\"\\]")
_SHELL_BLANKS = re.compile(r"[ \t\r\n]+")
# A word holding a quote or a backslash and longer than this is shown as `_OPAQUE_WORD` without
# being parsed. A real one exists (a `gh pr create --body` of more than 4,096 characters), and its
# line loses the preview of its first characters that the 120-character clip would have left. That
# is the safe side.
_READABLE_QUOTED_MAX = 4096


def _readable_word(
    word: str, *, results: recognition.Redactions | None = None, expanded: bool = True
) -> bool:
    """Whether a word holding whitespace splits cleanly and masks to itself.

    A shell's `-c` script that the parser could not unwrap, or a quoted argument list with a
    named flag in it, would otherwise show the half of a value that masking one word at a time
    leaves behind.
    """
    if _SHELL_QUOTING.search(word) is None:
        pieces = [piece for piece in _SHELL_BLANKS.split(word) if piece]
    elif len(word) > _READABLE_QUOTED_MAX:
        return False
    else:
        try:
            pieces = shlex.split(word)
        except ValueError:
            return False
    shown = redaction_words._base_words(pieces, expanded=expanded, results=results)  # noqa: SLF001
    return shown == pieces


def _command_line(
    words: list[str], raw: tuple[str, ...] = (), *, results: recognition.Redactions | None = None
) -> str:
    """A tier 3 command's line: masked as a check's is, an unreadable quoted word hidden whole."""
    return _render_line(words, raw, opaque=True, results=results)


def _hide_scripts(
    words: list[str], masked: list[str], *, results: recognition.Redactions, expanded: bool
) -> list[str]:
    scripts = command_reads.inline_script_words(words)
    return [
        scripts[at] + _OPAQUE_WORD
        if at in scripts
        else _OPAQUE_WORD
        if (re.search(r"\s", word) and not _readable_word(word, expanded=expanded, results=results))
        or (
            word != words[at]
            and re.search(r"\s", words[at])
            and not _readable_word(words[at], expanded=expanded, results=results)
        )
        else word
        for at, word in enumerate(masked)
    ]
