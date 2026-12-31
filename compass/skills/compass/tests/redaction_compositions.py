"""Cue shapes, the ways to put two or three side by side, and what each surface shows of them."""

from __future__ import annotations

import itertools
import zlib
from dataclasses import dataclass
from functools import cache, cached_property
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Final

from compass_runtime import (
    annotation_prompts,
    check_results,
    correction,
    harness_prompts,
    history,
    project_context,
    prompt_words,
    reading_maps,
    session_summary,
    shell_lexer,
    transcript_words,
    value_scrub,
)
from compass_runtime.plan import markdown, publish, tracker_linear
from compass_runtime.redaction import patterns
from compass_runtime.redaction import rows as redaction_rows
from compass_runtime.redaction import words as redaction_words

from .redaction_surfaces import SURFACES, render_text

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Iterator, Mapping

CUT: Final = check_results.TOOL_REPORT_TAIL_CHARS
TAGGED: Final = 16_384
# After the eight answers the spelling corpus reads: a command's own published line, its text as
# output, and an output that repeats the value, for the words after a plain
# program, for the words as the whole command, and for one `sh -c` script. Last, a prompt clipped
# as the board clips it.
TEXT: Final = (*SURFACES, "title", "tail", "repeat", "own", "script", "prompt")
# Callers that filter one text more than once: a reading's detail over what a command holds, a slash
# command, a summary, a correction, a goal choice, the words a transcript reader leaves for the
# summary and the goal menu, and an issue's text on the board.
CALLERS: Final = (
    "detail",
    "command",
    "summary",
    "correction",
    "choice",
    "menu",
    "issue",
    "board-text",
    "tracker-title",
    "done-when",
)
# A stored label, the same label read from disk, a saved one and a selector.
PROJECT: Final = ("label", "board", "saved", "selector")
# What each layout publishes. A title is clipped at 120 characters. In a longer layout a shorter mask
# moves that clip and brings in words that were never masked, so only the plain layout reads titles.
PUBLISHED: Final = {
    "text/plain": (*TEXT, *CALLERS),
    "text/long": tuple(name for name in TEXT if name != "title"),
    "text/cut": tuple(name for name in TEXT if name != "title"),
    "project/plain": PROJECT,
    "tagged/tagged": SURFACES[:6],
}


@dataclass(frozen=True)
class Shape:
    name: str
    family: str
    text: str
    kind: str = "mixed"

    @property
    def planted(self) -> bool:
        return "{}" in self.text


_ARMOUR = "-" * 5 + "{} PRIVATE KEY" + "-" * 5
# A nested login that a `holder` value ends with. No other shape holds this word.
_HELD: Final = "heron" + "5127"
_ENDING: Final = f'redis-cli x "redis-cli -a \'{_HELD}" && ls'
_ROWS: Final = {
    "header": (
        ("auth-bearer", "Authorization: Bearer {}"),
        ("auth-basic", "Authorization: Basic {}"),
        ("auth-bare", "Authorization: {}"),
        ("auth-equals", "Authorization=Custom {}"),
        ("auth-wrapped", "Authorization: Basic\n{}", "login"),
        ("auth-encoded", "Authorization%3A%20Bearer%20{}"),
        ("auth-quoted", "'Authorization': '{}'"),
        ("api-header", "X-Api-Key: {}"),
        ("api-folded", "X-Api-Key:\r\n {}"),
        ("api-middle", "X-Api-Key: " + "maple" * 6 + "\r\n {}\r\n wilQ==", "path"),
        ("api-start", "X-Api-Key: {}", "word"),
        ("api-option", "X-Api-Key: " + "maple" * 6 + "\r\n {}\r\n wilQ==", "option"),
        (
            "api-piece",
            "X-Api-Key: maple742815\r\n {} with the usual Authorization: header",
            "piece",
        ),
        ("api-vendor", "DD-API-KEY:\n{}"),
        ("api-wrapped-word", "X-Api-Key:\r\n{}", "word"),
        ("auth-wrapped-word", "Authorization: Bearer\r\n{}", "word"),
        ("auth-padded", "Authorization=maple742815=\r\n {}"),
        ("bearer", "Bearer {}"),
        ("digest", 'Authorization: Digest username="me", response="{}"'),
        ("service-header", "X-Auth-Key: {}"),
        ("service-plain", "X-Honeycomb-Team: {}"),
        ("service-quoted", "curl -H 'X-Registry-Auth: {}'"),
        ("api-dashed", "-X-Api-Key: {}"),
        ("api-tabbed", "X-Goog-Api-Key:\n\t{}"),
        ("auth-dashed", "--Authorization: {}"),
        ("auth-folded", "Authorization:\r\n {}"),
        ("auth-proxy", "Proxy-Authorization: {}"),
        # A name can start where a value or a placeholder ends, and take the older reading's cue.
        ("joined-placeholder", "X-Auth-Key:$KEY&X-Api-Key:{}", "short"),
        ("joined-service", "X-Api-Key: {}X-Auth-Key: maple742815"),
        ("folded-twice", "Authorization:\n{}\nAuthorization:\nmaple742815", "body"),
        ("api-short", "X-Api-Key: {}", "short"),
        ("service-short", "X-Auth-Key: {}", "short"),
        ("api-path", "X-Api-Key: {}\nsrc/app/report.md is ready"),
        ("api-path-end", "-X-Api-Key: {}\r\n/usr/local/bin/tool"),
        ("api-slashes", "X-Api-Key: " + "maple" * 6 + "\n{}", "slashes"),
        # The caller's next filter needs what a new mask would cover: a tag, a link, a command.
        ("service-tagged", "X-Auth-Key: <b>{}</b>"),
        ("service-link", "X-Functions-Key: https://hooks.example.org/{},maple742815"),
        ("service-link-end", "X-Functions-Key: https://hooks.example.org/maple742815,{}"),
        ("service-link-path", "-X-Api-Key: https://hooks.example.org/maple742815/{}"),
        ("service-tag-command", "X-Auth-Key: <b>maple742815</b> then sshpass -p {} ssh me@host"),
        # Only the last header step reads these. No older pattern knows the shape.
        ("auth-setting", "Authorization: {} region=west"),
        ("vault-token", "X-Vault-Token: {}"),
        ("digest-second", 'Proxy-Authorization: Digest nc=1, response="{}"'),
        ("auth-field", "--Set-Cookie:: --X-Auth-Key:\n-Proxy-Authorization:id={}"),
    ),
    "cookie": (
        ("cookie", "Cookie: id={}"),
        ("cookie-second", "Cookie: theme=dark; id={}"),
        ("cookie-word", "Cookie: id={}", "word"),
        ("cookie-wrapped-word", "Cookie: id=\r\n{}", "word"),
        ("cookie-wrapped", "Cookie: id=\n{}"),
        ("set-cookie", "Set-Cookie: id={}; Path=/"),
        ("cookie-dashed", "-Cookie: id={}"),
        ("cookie-folded", "Cookie:\n id={}"),
        ("cookie-map", 'cookies: {"theme": null, "id": "{}"}'),
        ("cookie-nameless", "Cookie: {}="),
    ),
    "flag": (
        ("flag", "--password {}"),
        ("flag-equals", "--token={}"),
        ("flag-compound", "--service-key {}"),
        ("flag-comma", "--service-key,{}"),
        ("flag-skipped", "--service-key,-p{}", "code"),
        ("flag-call", "--client-secret={}(x)"),
        ("flag-hidden", "--token\u200b{}"),
        ("flag-reset", "--service-key\x1b[0m {}"),
        ("flag-quoted", '--password "{}"', "phrase"),
        ("flag-short", "-p {}"),
        ("flag-holds-header", "--password '{}+X-Auth-Key:maple742815'"),
        ("flag-holds-pair", "--password 'maple742815,{}'"),
        ("flag-short-hidden", "-p=\u200b{}"),
    ),
    "assignment": (
        ("password", "password={}"),
        ("password-word", "password={}", "word"),
        ("environment", "DB_PASS={}"),
        ("token", "token: {}"),
        ("secret-quoted", "secret='{}'"),
        ("password-open", 'password="maple {}'),
        ("password-nested", 'password="APP_SALT={}"'),
        ("password-hidden", "pass\u200bword={}"),
        ("password-encoded", "password%3D{}"),
        ("json", '{"api_key": "{}"}'),
        ("cloud", "AccountKey={}=="),
        ("npm", "_authToken={}"),
        ("element", "<password>{}</password>"),
        ("attribute", '<a token="{}">'),
    ),
    "command": (
        ("mysql", "mysql -h mysql -p{}"),
        ("mysql-sudo", "- sudo -E mysql -h mysql -p{}"),
        ("mysql-quoted", 'docker exec c sh -c "mysql -h mysql -p{}"'),
        # A client inside another client's quoted option, with its own quote left open or closed.
        ("nested-open", 'redis-cli -e"mysql -u me -a \'{}" x'),
        ("nested-host-open", 'redis-cli --host="http GET x -a \'{}" x'),
        ("nested-option-open", 'sshpass --opt="redis-cli -p \'{}\\" x'),
        ("nested-escaped-open", 'sshpass -p\\"http --host=redis-cli -p \'{}\\" x'),
        ("nested-word-open", 'redis-cli x "redis-cli -a \'{}" && ls'),
        ("nested-single-open", "mysql --init-command='redis-cli -a \"{}' && ls"),
        ("nested-reopened", "redis-cli x \"redis-cli -a '{}\" && echo 'hi'"),
        # The login is the end of another hidden value, and the output repeats that value whole.
        ("nested-in-assignment", f"CREDS={{}} {_ENDING}", "holder"),
        ("nested-in-header", f"http example.org X-Honeycomb-Team:{{}} && {_ENDING}", "holder"),
        ("nested-in-cookie", f"http example.org Cookie:{{}}= && {_ENDING}", "holder"),
        ("nested-in-nested", f'redis-cli x "redis-cli -a \'{{}}" && {_ENDING}', "holder"),
        ("nested-closed", "redis-cli -e\"mysql -u me -a '{}'\" x"),
        ("mysql-encoded", "$%20mysql%20-h%20mysql%20-p{}"),
        ("redis", "- redis-cli -a {}"),
        ("docker-login", "docker login -u me -p {}"),
        ("sshpass", "sshpass -p {}"),
        ("curl-login", "curl -u me:{}"),
        ("curl-header", "curl -H 'X-Api-Key: {}'"),
        ("curl-cookie", "curl -b 'id={}'"),
    ),
    "address": (
        ("userinfo", "https://me:{}@example.org/x"),
        ("query", "https://example.org/a?token={}"),
        ("webhook", "https://hooks.slack.com/services/T0/B0/{}"),
    ),
    "vendor": (("vendor", "gh" + "p_{}", "body"),),
    "armour": (
        ("armour", _ARMOUR.format("BEGIN") + "\n{}\n" + _ARMOUR.format("END"), "body"),
        ("armour-open", _ARMOUR.format("BEGIN") + "\n{}", "body"),
    ),
    # A login typed as a plain sentence, "my password is ...", is not masked, so it has no shape.
    "label": (("label-login", "login: {}"),),
    # In view alone. An earlier mask or an open cue can still owe the reader these.
    "bare": (
        ("bare", "{}"),
        ("bare-login", "{}", "login"),
        ("bare-word", "{}", "word"),
        ("bare-piece", "{}", "piece"),
        ("bare-short", "{}", "short"),
    ),
    # Only what is left of a cue whose start an older version cut off.
    "clipped": (
        ("clipped-arrow", "->{}"),
        ("clipped-name", "->rd={}"),
        ("clipped-token", "-token {}"),
        ("clipped-short", "->{}", "short"),
        ("clipped-line", "->\r\n{}", "short"),
        ("clipped-cookie", "->kie: id={}", "short"),
    ),
    # No value of their own. Each is evidence some rule reads: a cue owing a
    # value, an exception's wording, a quote or tag end, an earlier mask.
    "neighbour": (
        ("owing-auth", "Authorization:"),
        ("owing-basic", "Authorization: Basic"),
        ("owing-cookie", "Cookie:"),
        ("owing-api", "X-Api-Key:"),
        ("owing-flag", "--service-key"),
        ("owing-short", "-p"),
        ("owing-name", "--token Authorization"),
        ("owing-password", "password="),
        ("owing-quote", 'password="'),
        ("masked", "password='" + patterns.SECRET_MARKER + "'"),
        ("usual", "with the usual value."),
        ("retry", "then retry it."),
        ("sentence", "Next sentence follows."),
        ("setting", "region=west"),
        ("public-path", "/v1/projects/metrics"),
        ("path-line", "src/app/report.md is ready"),
        ("public-query", "https://example.org/a?lang=en"),
        ("search", 'grep -e "redis-cli -a README.md"'),
        ("runner", "docker compose up -d"),
        ("shell-open", 'docker exec c sh -c "'),
        ("reset", "\x1b[0m\x1b[39m"),
        ("comment-end", "-->"),
        ("comment-open", "<!--"),
        ("tag", "<b>Note</b>"),
        ("double-quote", '"'),
        ("single-quote", "'"),
        ("backtick", "`"),
        ("bracket", ")"),
        ("equals", "="),
        ("null", '""'),
    ),
}
SHAPES: Final = {
    row[0]: Shape(row[0], family, *row[1:]) for family, rows in _ROWS.items() for row in rows
}
JOINERS: Final = {
    "none": "",
    "space": " ",
    "tab": "\t",
    "line": "\n",
    "crlf": "\r\n",
    "fold": "\r\n ",
    "blank-line": "\n\n",
    "unicode-line": "\u2028",
    "no-break": "\u00a0",
    "comma": ",",
    "comma-space": ", ",
    "semicolon": "; ",
    "ampersand": "&",
    "and": " && ",
    "pipe": " | ",
    "dash": "-",
    "percent-space": "%20",
    "percent-comma": "%2C",
    "percent-semicolon": "%3B",
    "percent-dash": "%2D",
    "semicolon-dash": "%3B-",
    "space-dash": "%20-",
    "percent-line": "%0D%0A",
    "entity-comma": "&#44;",
    "entity-less": "&lt;",
    "escaped-line": "\\n",
    "continued": " \\\n",
    "invisible": "\u200b",
    "colour": "\x1b[0m",
    "tag": "<b>",
    "comment": "<!-- x -->",
}

GLUE: Final = ("", "-", "%2D", "\u200b")
# Three in a row, over fewer shapes: two dozen in each place is already 13,824.
CORE: Final = [
    "auth-bearer",
    "auth-basic",
    "api-header",
    "api-middle",
    "cookie",
    "flag",
    "flag-skipped",
    "flag-quoted",
    "password",
    "password-word",
    "password-open",
    "secret-quoted",
    "mysql",
    "mysql-quoted",
    "query",
    "vendor",
    "clipped-arrow",
    "owing-auth",
    "owing-api",
    "owing-flag",
    "owing-short",
    "masked",
    "usual",
    "reset",
]
CORE_JOINERS: Final = [
    "space",
    "line",
    "fold",
    "comma-space",
    "percent-space",
    "entity-comma",
    "dash",
    "tag",
]


COMMON: Final = ["space", "line", "fold"]
LABELS: Final = [
    "auth-bearer",
    "auth-equals",
    "auth-padded",
    "auth-wrapped-word",
    "api-header",
    "api-wrapped-word",
    "bearer",
    "cookie",
    "cookie-word",
    "cookie-wrapped",
    "cookie-wrapped-word",
    "flag",
    "password",
    "password-word",
    "clipped-arrow",
    "clipped-name",
    "clipped-token",
    "clipped-short",
    "clipped-line",
    "clipped-cookie",
    "bare",
    "bare-word",
    "owing-auth",
    "owing-cookie",
    "owing-name",
    "comment-end",
]


@dataclass(frozen=True)
class Case:
    """`plane` keeps labels and selectors apart from text, so neither run pays for the other."""

    plane: str
    layout: str
    shapes: tuple[str, ...]
    joiners: tuple[str, ...] = ()
    start: int = 0

    @cached_property
    def name(self) -> str:
        """What a failure prints. It never holds a planted value."""
        chain = self.shapes[0] + "".join(
            f" +{joiner}+ {shape}"
            for joiner, shape in zip(self.joiners, self.shapes[1:], strict=True)
        )
        return f"{self.plane}/{self.layout}: {chain}" + f" in place {self.start}" * (
            not self.joiners
        )


# The planted words of the first, second and third place. No five characters repeat between places
# or appear in a shape, so a fragment names the place it came from. Nothing here is a real login.
_WORDS = (("violet", "marigold"), ("falcon", "saffron"), ("walrus", "juniper"))
_SHORT = ("Zq7" + "wR4x", "Kd9" + "vT2m", "Hb3" + "xN8p")
_NUMBERS = (742815, 851739, 306192)
EARLIER: Final = "quokka" + "wombat"


@cache
def value(place: int, kind: str, layout: str) -> str:
    first, second = _WORDS[place]
    number = str(_NUMBERS[place])
    if layout == "long":
        # Past the 512-character scan. The tail a scan could leave is unlike the start.
        return "".join(f"{first}{n}{second}" for n in range(40)) + number
    return {
        "mixed": first + number + second.title(),
        "word": first + second,
        "login": first + number[:2],
        "piece": second[:5],
        "short": _SHORT[place],
        "path": f"/v1/{first}/{second}",
        "option": f"--{first}-{second}",
        "slashes": f"{first}/{number}{second}/{first.title()}.md",
        "code": "$" + first + number,
        "phrase": f"{first} {second}{number}",
        "holder": f"{first}{number}{second.title()},-p{_HELD}",
        "body": (first + number + second.title()) * 2 + "Q7",
    }[kind]


def planted(case: Case) -> dict[int, str]:
    return {
        place: value(place, SHAPES[name].kind, case.layout if place == 0 else "plain")
        for place, name in enumerate(case.shapes, case.start)
        if SHAPES[name].planted
    }


def compose(case: Case) -> str:
    values = planted(case)
    parts = [
        SHAPES[name].text.replace("{}", values.get(place, ""))
        for place, name in enumerate(case.shapes, case.start)
    ]
    body = parts[0] + "".join(
        JOINERS[joiner] + part for joiner, part in zip(case.joiners, parts[1:], strict=True)
    )
    if case.layout in ("cut", "long"):
        # The output cut lands inside the first shape, or in its value when that is long.
        body = f"{EARLIER} {body}\nDone. "
        filler = "ordinary words " * (CUT // 15 + 1)
        body += filler[: max(0, CUT + len(EARLIER) + 1 + len(parts[0]) // 2 - len(body))]
    elif case.layout == "tagged":
        body = "Start. <b> " + body + "\n" + "ordinary words " * (TAGGED // 15)
    return body


def _argv(raw: str) -> list[str]:
    return (["curl", "-H"] if raw.startswith("Authorization") else ["cmd"]) + raw.split()


CONFIG: Final[Any] = SimpleNamespace(
    home="/Users/nobody", prompt_path_collapse_min_length=24, os_name="posix"
)
COMMAND: Final = (
    "<command-message>ship</command-message>\n<command-name>/ship</command-name>\n"
    "<command-args>{}</command-args>"
)


def _caller_answers(raw: str, echoes: Collection[str], held: Collection[str]) -> dict[str, str]:
    """What each of `CALLERS` publishes of `raw`. A detail also repeats every value the command
    holds, as it stands and after a header's name."""
    said = [f"value {word} ok" for word in (*echoes, *sorted(held))]
    said += [f"It sent X-Auth-Key: {word}" for word in sorted(held)]
    cap = len(raw) * 2 + 64
    choice = annotation_prompts.prompt_choice("f", 1.0, raw, 4096)
    words, _ = transcript_words._unfinished_goal_words(raw)
    menu = annotation_prompts.prompt_choice("f", 1.0, words, 4096)
    entry: Any = SimpleNamespace(words=words, kind="person")
    return {
        "detail": "\n".join(
            reading_maps._detail(text, held, scrub_partial=False)[0] for text in said
        ),
        "command": prompt_words.command_direction(CONFIG, COMMAND.replace("{}", raw)) or "",
        "summary": session_summary._message_text(entry)[1],
        "correction": correction.neutralised(raw, cap) or "",
        "choice": choice["text"] if choice else "",
        "menu": menu["text"] if menu else "",
        "issue": markdown._issue_words(raw),
        "board-text": publish._text(raw) or "",
        "tracker-title": tracker_linear._title(raw) or "",
        "done-when": markdown.description_done_when(f"Done when: {raw}") or "",
    }


def answers(
    plane: str, raw: str, echoes: Collection[str], *, caller: bool = True
) -> dict[str, str]:
    """Every place `raw` can be published on this plane, through the published path."""
    if plane == "project":
        label = "team-" + raw if raw[:2] != "->" else raw
        return {
            "label": redaction_rows.redact_project_label(label),
            "board": redaction_rows.redact_project_label(label, clipped=False),
            "saved": history._text(label, project=True),
            "selector": ":".join(project_context.masked_focus(("claude", raw))),
        }
    text = render_text(raw, len(raw) * 2)
    if plane == "tagged":
        return text
    words = _argv(raw)
    known = redaction_words.masked_values(words)
    inner = redaction_words.masked_values(["sh", "-c", raw])

    def repeated(values: Iterable[str]) -> str:
        return "\n".join(
            check_results._scrubbed_tail(f"value {word} ok", values) for word in echoes
        )

    return {
        **text,
        "words": " ".join(redaction_words.mask_words(words)),
        # One echo each: a value the command never registered must not hide behind one it did.
        "echo": "\n".join(value_scrub.scrub_values("echo " + word, known) for word in echoes),
        "title": shell_lexer._command_line(words, tuple(words)),
        "tail": check_results._scrubbed_tail(raw, known),
        "repeat": repeated(known),
        "own": repeated(redaction_words.masked_values(raw.split())),
        "script": repeated(inner),
        "prompt": redaction_rows.redact_clip(raw, harness_prompts.LAST_PROMPT_CAP_CHARS),
        **(_caller_answers(raw, echoes, inner) if caller else {}),
    }


def visible(shown: str, word: str) -> bool:
    return any(word[i : i + 5] in shown for i in range(len(word) - 4))


def surfaces(case: Case) -> tuple[str, ...]:
    return PUBLISHED[f"{case.plane}/{case.layout}"]


def _expected(case: Case, raw: str, place: int, word: str, surface: str) -> bool:
    """Whether the clip leaves room for this value, so that hiding it is the filter's doing.

    A mask shortens the text and moves the clip. A value past the end of a title or a prompt, or text
    with no cue before the output cut, can then come into view although nothing ever recognized it.
    """
    if surface == "prompt":
        # Five characters are enough to count as visible, so that many have to fit.
        return raw.index(word) + 5 <= harness_prompts.LAST_PROMPT_CAP_CHARS
    if surface == "title":
        line = " ".join(_argv(raw))
        return line.index(word) + len(word) <= shell_lexer.TOOL_REPORT_LINE_CHARS
    if surface in ("output", "tail"):
        cued = SHAPES[case.shapes[place - case.start]].family not in ("bare", "clipped")
        return cued or raw.index(word) >= len(raw) - CUT
    return True


def verdict(case: Case) -> str:
    """One digit for each surface. Bits 1, 2 and 4 are the values in view, by place."""
    words = planted(case)
    raw = compose(case)
    shown = answers(case.plane, raw, words.values(), caller=case.layout == "plain")
    return "".join(
        str(
            sum(
                1 << place
                for place, word in words.items()
                if visible(shown[name], word) and _expected(case, raw, place, word, name)
            )
        )
        for name in surfaces(case)
    )


def _apart(case: Case, place: int, surface: str) -> bool:
    """Whether the cue at `place` is still a cue here. Text glued to its front spells another word,
    and an argument vector only splits at whitespace. An echo also needs the value to end there."""
    family = SHAPES[case.shapes[place]].family
    # Bare text is no cue, and an older version only cut a cue at the start of its label.
    if family == "bare" or (family == "clipped" and place):
        return False
    before = JOINERS[case.joiners[place - 1]] if place else " "
    after = JOINERS[case.joiners[place]] if place < len(case.joiners) else " "
    if surface in ("words", "echo", "title", "repeat", "own", "script"):
        echoed = surface in ("echo", "repeat", "own", "script")
        return before[-1:].isspace() and (not echoed or after[:1].isspace())
    return surface in PROJECT or before not in GLUE


def revealed(case: Case, verdicts: Mapping[Case, str]) -> dict[str, int]:
    """The values in view on a surface that masks the same cue when nothing is beside it."""
    found: dict[str, int] = {}
    for place in planted(case) if len(case.shapes) > 1 else ():
        alone = verdicts[Case(case.plane, case.layout, case.shapes[place : place + 1], (), place)]
        for old, new, name in zip(alone, verdicts[case], surfaces(case), strict=True):
            if int(new) & ~int(old) & 1 << place and _apart(case, place, name):
                found[name] = found.get(name, 0) | 1 << place
    return found


# Which of every `DRAWS` chains each layout records, for each way of making chains: the first draw and
# how many follow it. A checksum of the chain's name picks them, so a new shape or joiner, or a larger
# count, adds cases without dropping any that the merge base recorded.
DRAWS: Final = 2400
Shares = dict[str, dict[str, tuple[int, int]]]
SHARES: Final[Shares] = {
    "pairs": {
        "text/plain": (0, 80),
        "text/long": (80, 20),
        "text/cut": (100, 40),
        "project/plain": (140, 10),
        "tagged/tagged": (150, 1),
    },
    # The joins people type most, and the cues a folder name or a selector can hold.
    "common": {"text/plain": (0, 500)},
    "labels": {"project/plain": (0, 800)},
    "triples": {"text/plain": (0, 12), "text/cut": (12, 6), "project/plain": (18, 12)},
}
# A pull request runs one in this many.
SAMPLED: Final = {"plain": 8, "long": 16, "cut": 16, "tagged": 24}
Axes = dict[str, dict[str, str]]


def axes() -> Axes:
    """What the plan is drawn from. A recorded spelling cannot be edited, only added to."""

    def mark(text: str) -> str:
        return f"{zlib.crc32(text.encode()):08x}"

    shapes = {name: mark(f"{shape.kind} {shape.text}") for name, shape in SHAPES.items()}
    joiners = {name: mark(text) for name, text in JOINERS.items()}
    kinds = sorted({shape.kind for shape in SHAPES.values()})
    return {
        "shapes": shapes,
        "joiners": joiners,
        "core_shapes": {name: shapes[name] for name in CORE},
        "core_joiners": {name: joiners[name] for name in CORE_JOINERS},
        "common_joiners": {name: joiners[name] for name in COMMON},
        "labels": {name: shapes[name] for name in LABELS},
        "values": {
            kind: mark(" ".join(value(place, kind, "plain") for place in range(3)))
            for kind in kinds
        },
    }


def _alone(using: Axes, layouts: Collection[str]) -> Iterator[tuple[Case, int]]:
    """Every case is read against its cues alone, so all of those are recorded."""
    for name, place in itertools.product(using["shapes"], range(3)):
        for published in layouts:
            plane, layout = published.split("/")
            # Nothing tagged has a third place, and each of those takes half a second.
            if SHAPES[name].planted and (layout != "tagged" or place < 2):
                drawn = zlib.crc32(f"{name} {place} {layout}".encode())
                # A tagged message is slow. The rest all run, whatever the sample draws.
                yield Case(plane, layout, (name,), (), place), drawn if layout == "tagged" else 0


def plan(
    using: Axes,
    shares: Shares = SHARES,
    draws: int = DRAWS,
    layouts: Collection[str] = tuple(PUBLISHED),
) -> dict[Case, bool]:
    """Every recorded case, and whether a pull request runs it. A record names its own arguments, so
    an older one still reads after a share, a layout or a surface is added."""
    cases: dict[Case, bool] = {}

    def add(case: Case, drawn: int) -> None:
        cases.setdefault(case, drawn % SAMPLED[case.layout] == 0)

    for case, drawn in _alone(using, layouts):
        add(case, drawn)
    for way, shapes, joiners, length in (
        ("pairs", "shapes", "joiners", 2),
        ("common", "shapes", "common_joiners", 2),
        ("labels", "labels", "joiners", 2),
        ("triples", "core_shapes", "core_joiners", 3),
    ):
        windows = shares.get(way, {}).items()
        for chain in itertools.product(using[shapes], repeat=length) if windows else ():
            if not any(SHAPES[name].planted for name in chain):
                continue
            for joins in itertools.product(using[joiners], repeat=length - 1):
                drawn = zlib.crc32(" ".join((*chain, *joins)).encode())
                for published, (first, count) in windows:
                    if first <= drawn % draws < first + count:
                        plane, layout = published.split("/")
                        add(Case(plane, layout, chain, joins), drawn // draws)
    return cases
