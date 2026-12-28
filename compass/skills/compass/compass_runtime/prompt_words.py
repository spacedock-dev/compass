"""What a typed prompt says: its title, its direction, and what a harness wrote around it."""

from __future__ import annotations

import itertools
import re
import unicodedata
from typing import TYPE_CHECKING, Any

from . import harness_prompts
from .redaction import patterns, prose, rows

if TYPE_CHECKING:
    from .config import RuntimeConfig


# ---------------------------------------------------------------------------
# Prompt titles

# Harness-injected wrappers around a user prompt. A slash command arrives as
# `<command-name>/plugin</command-name>` and a dispatched worker's instructions
# as `<teammate-message teammate_id="...">`, so the naive "first line of the
# first prompt" title renders raw markup. Measured over 248 real transcripts,
# 138 titles began with one of these.
#
# The underscore in the name class is not decoration. Claude spells its wrappers
# with hyphens, Codex spells its own with underscores — `<recommended_plugins>`,
# `<environment_context>`, `<subagent_notification>`, `<user_shell_command>`,
# `<turn_aborted>` — and without `_` those five survived stripping and the title
# rendered as the bare tag. Measured across 24,636 user-role texts: 312 titles
# change, every one of them from a bare tag to the text it wrapped, and 0 of the
# 21,899 Claude texts move at all, because no Claude wrapper carries an
# underscore.
_PROMPT_TAG_RE = re.compile(r"</?[a-z][a-z0-9_-]*(?:\s[^>]*?)?/?>", re.IGNORECASE)
_COMMAND_NAME_RE = re.compile(r"<command-name>\s*(.*?)\s*</command-name>", re.DOTALL)
_COMMAND_ARGS_RE = re.compile(r"<command-args>\s*(.*?)\s*</command-args>", re.DOTALL)
# A filesystem path, not a URL: `://` is excluded so a GitHub link survives
# whole, since the repo and PR number in it are the informative part. Absolute
# paths otherwise eat the entire title budget and say nothing a basename does
# not, and a dispatch prompt naming a UUID temp file is the worst of them.
_PROMPT_PATH_RE = re.compile(r"(?<!:)(?<![\w/])(?:~|/[^\s/]+)(?:/[^\s/]+)+/?")


def shorten_paths(config: RuntimeConfig, text: str) -> str:
    """Collapse long absolute filesystem paths in a title to their last segment."""

    def basename(match: re.Match[str]) -> str:
        path = match.group(0)
        # Only collapse a path long enough to be the problem this solves. Across
        # the transcripts sampled the median slash-run is 11 characters and the
        # 90th percentile is 140: the short ones are mostly not paths at all, and
        # collapsing them corrupts real content. `^/api/v1/users$` became
        # `^users$` before this.
        if len(path) < config.prompt_path_collapse_min_length:
            return path
        return path.rstrip("/").rpartition("/")[2] or path

    return _PROMPT_PATH_RE.sub(basename, text)


def clip(text: str, limit: int) -> str:
    """Trim to ``limit`` on a word boundary where one is close enough.

    Cutting mid-word reads as damage rather than as truncation: "tell all
    subagents and tea" looks like a bug. Falling back to a hard cut keeps the
    bound absolute for a single long token such as a URL.
    """
    if len(text) <= limit:
        return text
    head = text[:limit].rstrip()
    space = head.rfind(" ")
    # Only honour a boundary in the last third, so one long token cannot
    # shrink the title to a couple of words.
    kept = head[:space] if space > limit * 2 // 3 else head
    # A hard cut can land on punctuation, and ".…" reads as a typo.
    kept = kept.rstrip(" .,;:-_/(")
    # It can also land inside a decomposed grapheme, leaving accent marks whose
    # base character was cut away to combine with the ellipsis instead.
    while kept and unicodedata.combining(kept[-1]):
        kept = kept[:-1]
    return kept + "…"


def _command_argument(raw: str) -> str:
    masked = rows._base_secrets(raw)  # noqa: SLF001
    plain = _PROMPT_TAG_RE.sub(" ", masked)
    if plain == masked:
        return masked.strip()
    # The old title made tags spaces. That can expose a flag or a cue
    # invisible in the literal argument, as in --token<em>value</em>.
    # Never undo either mask when the two readings disagree.
    literal = prose._base_prose(masked)  # noqa: SLF001
    folded = " ".join(plain.split())
    projected = " ".join(_PROMPT_TAG_RE.sub(" ", literal).split())
    legacy = prose._base_prose(folded)  # noqa: SLF001
    scrubbed = rows._base_text(legacy, len(legacy) * len(patterns.SECRET_MARKER) + 1)  # noqa: SLF001
    if scrubbed not in (folded, projected):
        return patterns.SECRET_MARKER
    return literal


# A heading mark opening the line, and a single pair of code marks: the two pieces of Markdown a
# title is read without. `#general`, `Fix #12` and a lone or doubled backtick are words.
_HEADING_MARK_RE = re.compile(r"^#{1,6} ")
_CODE_MARKS_RE = re.compile(r"(?<!`)`([^`]+)`(?!`)")


def _plain_words(line: str) -> str:
    plain = _CODE_MARKS_RE.sub(r"\1", _HEADING_MARK_RE.sub("", line)).strip()
    # Masked again, because a mark can be all that kept a credential from being recognised.
    return rows._base_secrets(plain) if plain else line  # noqa: SLF001


def prompt_title(
    config: RuntimeConfig, text: str, limit: int | None = 80, *, plain: bool = False
) -> str | None:
    """A readable one-line title from a raw user prompt, or None.

    Slash commands keep their name and any arguments, so `/plugin` reads as
    `/plugin` rather than as the markup it arrived in. Everything else has its
    wrapper tags removed and falls back to the first line with real content in
    it, which is what makes a `<teammate-message>` show the instruction instead
    of the envelope. ``None`` leaves the rendered words whole for a direction;
    ordinary titles retain their character bound. ``plain`` is for a session's name:
    it drops the Markdown marks a heading or quoted word arrives with.
    """
    shown = _base_title(config, text, limit, plain=plain)
    return shown and rows.HEADERS.cover(shown, unframed(text))


def bounded_title(config: RuntimeConfig, text: str, cap: int, *, plain: bool = False) -> str:
    """`prompt_title` as a row holds it, or "". `clip` puts its ellipsis after the cut, so a clipped
    title is `cap + 1` characters."""
    shown = rows._base_text(  # noqa: SLF001
        _base_title(config, text, cap, plain=plain), cap + 1
    )
    return rows.HEADERS.cover(shown, unframed(text))


def _base_title(
    config: RuntimeConfig, text: str, limit: int | None, *, plain: bool = False
) -> str | None:
    # Capture the original framing first: a cued value next to a closing
    # wrapper can consume that wrapper when the entire record is redacted.
    name = _COMMAND_NAME_RE.search(text)
    if name and name.group(1):
        args = _COMMAND_ARGS_RE.search(text)
        command = rows._base_secrets(name.group(1)).strip()  # noqa: SLF001
        argument = _command_argument(args.group(1)) if args else ""
        joined = f"{command} {argument}".strip() if argument else command
        rendered = " ".join(shorten_paths(config, joined).split())
        return (clip(rendered, limit) if limit is not None else rendered) or None
    text = rows._base_secrets(text)  # noqa: SLF001
    for line in _PROMPT_TAG_RE.sub("", text).split("\n"):
        collapsed = " ".join(shorten_paths(config, line).split())
        if collapsed:
            if plain:
                collapsed = _plain_words(collapsed)
            return clip(collapsed, limit) if limit is not None else collapsed
    return None


# Which tag a Claude Code slash-command record opens with says who ran the
# command. Measured 2026-10-01 over the local store's main-thread, non-meta user
# records carrying `<command-name>`: all 1,477 that open with `<command-message>`
# are followed by an `isMeta` record holding the command's expanded prompt (a
# skill, or a built-in such as `/review` that asks the model for work), and all
# 945 that open with `<command-name>` are followed by `<local-command-stdout>`,
# `-stderr` or a system record, 903 of them after a `<local-command-caveat>` (a
# local command the harness ran itself: `/clear`, `/login`, `/plugin`, `/compact`
# and 15 more). No command name falls in both. The cross-record signals agree
# with the tag order, but a per-record reader cannot see them, so the order is
# the signal and they are the evidence for it.
_LOCAL_COMMAND_RE = re.compile(r"^\s*<command-name>")
_PROMPT_COMMAND_RE = re.compile(r"^\s*<command-message>")


def redact_command_framing(text: str) -> str:
    """Mask raw command fields before extraction, preserving their actual delimiters.

    Only a first step: every reader of a record filters these words again, so the header values
    are left to the answer that reader finishes.

    A cue's value must end at the captured native field, not at its closing tag.
    Ordinary strings use the usual scrub. Missing closing tags remain missing;
    malformed overlapping fields fall back to the usual whole-record scrub.
    """
    if not (_LOCAL_COMMAND_RE.match(text) or _PROMPT_COMMAND_RE.match(text)):
        return rows._base_secrets(text)  # noqa: SLF001
    # This scrub runs before extraction's cap, so boundary discovery must be
    # linear even when a large malformed field ends in whitespace without a tag.
    spans = []
    for field in ("message", "name", "args"):
        opening = f"<command-{field}>"
        start = text.find(opening)
        if start < 0:
            continue
        start += len(opening)
        end = text.find(f"</command-{field}>", start)
        if end >= 0:
            spans.append((start, end))
    spans.sort()
    if any(left[1] > right[0] for left, right in itertools.pairwise(spans)):
        return rows._base_secrets(text)  # noqa: SLF001
    edges = [0, *itertools.chain.from_iterable(spans), len(text)]
    return "".join(
        rows._base_secrets(text[start:end])  # noqa: SLF001
        for start, end in itertools.pairwise(edges)
    )


def harness_control_prompt(config: RuntimeConfig, text: str) -> bool:
    """Whether a raw user prompt drives the harness rather than the work.

    The one rule the observed record (`command_direction`), the goal slot
    (`observer._user_directives`) and the instruction line (`states_work`) read,
    so the three cannot disagree about a command again. A local command is a
    control by the tag it opens with, arguments or none: `/compact keep notes`
    rendered past `harness_prompts.harness_control`'s bare-token match and was published
    as both a goal and the work asked for. A prompt command is a control only by
    name on that list (`/insights`). Anything else, a Codex `/login` typed as
    plain text included, is asked of the list on the line `prompt_title` renders.
    """
    if _LOCAL_COMMAND_RE.match(text):
        return True
    if _PROMPT_COMMAND_RE.match(text):
        name = _COMMAND_NAME_RE.search(text)
        return name is None or harness_prompts.harness_control(name.group(1))
    return harness_prompts.harness_control(
        _base_title(config, text, harness_prompts.INSTRUCTION_CAP_CHARS)
    )


def command_direction(config: RuntimeConfig, text: str) -> str | None:
    """A Claude Code slash-command record as the direction it gives, rendered whole.

    None when ``text`` is not a slash-command record, so the caller reads it as
    any other message. "" when `harness_control_prompt` calls it a control.
    Otherwise `prompt_title`'s own rendering, unclipped: the caller bounds it
    after redaction, as it bounds an ordinary message.
    """
    shown = _base_direction(config, text)
    return shown and rows.HEADERS.cover(shown, unframed(text))


def _base_direction(config: RuntimeConfig, text: str) -> str | None:
    if not (_LOCAL_COMMAND_RE.match(text) or _PROMPT_COMMAND_RE.match(text)):
        return None
    # Compass's own command is no direction either, but it is not a control: a control stops the
    # first-prompt read, and this is skipped past like an injected record (`_first_prompt_record`).
    if harness_control_prompt(config, text) or harness_prompts.compass_command(text):
        return ""
    if "<command-args>" in text and "</command-args>" not in text:
        name = _COMMAND_NAME_RE.search(text)
        arrived = _command_argument(text.split("<command-args>", 1)[1])
        joined = " ".join(shorten_paths(config, arrived).split())
        command = rows._base_secrets(name.group(1)).strip() if name else ""  # noqa: SLF001
        return f"{command} {joined}".strip() + "\u2026"
    return _base_title(config, text, None) or ""


_COMMAND_FIELD = re.compile(r"</?command-(?:message|name|args)>")


def unframed(text: str) -> str:
    """The source a finished answer reads its headers from. A slash command's own tags are breaks
    there: with its closing tag behind it, a key alone on its line is no longer alone."""
    return _COMMAND_FIELD.sub("\n", text)


def command_cut(text: str) -> bool:
    """Only a single native frame accounts for every word the reader can Keep.

    A literal closing delimiter can look like the end of the field. Even two
    identical parses cannot prove completeness when words follow it or another
    field begins inside it.
    """
    position = 0
    fields = iter(_COMMAND_FIELD.finditer(text))
    for field in ("message", "name", "args"):
        opening = next(fields, None)
        if opening is None:
            return field != "args" or bool(text[position:].strip())
        if text[position : opening.start()].strip() or opening.group() != f"<command-{field}>":
            return True
        closing = next(fields, None)
        if closing is None or closing.group() != f"</command-{field}>":
            return True
        position = closing.end()
    return bool(text[position:].strip())


# ---------------------------------------------------------------------------
# The instruction line
#
# Two harnesses answer "what is this session working on" badly in opposite ways.
# Codex publishes nothing, because its prompt has moved record shape and sits a
# median 350 KB outside the bounded tail (DRC-4264); Claude publishes a title
# generated once from the opening prompt and never refreshed, which names
# finished work on three long sessions in four (DRC-4266). The answer to both is
# one labelled second line, built here so the two readers cannot disagree about
# what it may say.
#
# The rule, and every clause of it is load-bearing:
#
#   the newest GENUINE prompt states work  -> that, labelled "asked"
#   it is a bare continuation ("proceed")  -> the agent's own turn-start
#                                             statement of intent, labelled
#                                             "agent"; else the newest older
#                                             prompt that states work, labelled
#                                             "earlier", and only when no
#                                             compaction boundary intervenes
#   none of those                          -> NOTHING
#
# Nothing, rather than a best guess, because the page's fallback is a `||` chain:
# a wrong value there does not merely mislead, it permanently masks the project
# name that would otherwise show. A confident wrong line is worse than a blank.
#
# The label is not decoration either. It is what makes a second-hand line
# survivable: "agent" says an agent said this about itself, "earlier" says this
# is not the newest thing asked. Without one, the same text is a claim the
# runtime cannot support, which is why `harness_prompts.instruction_line` refuses to
# publish an unlabelled reading.


def states_work(config: RuntimeConfig, text: str) -> bool:
    """Does this prompt, AS THE PAGE WILL RENDER IT, name work?

    Rendered first and counted second, never the other way round. A slash
    command arrives as 60 characters of markup that `prompt_title` reads back out
    as `/burndown DRC-4266 and the board`; counting words on the raw record calls
    that a bare continuation and buries the one thing the operator actually
    asked for.

    The RENDERING decides the shape; the BODY decides the word count. Those are
    two different questions and reading both off `prompt_title` conflated them,
    because that function returns line 1 only. Counting there called 97 of 2,066
    local newest prompts bare when the operator had written an instruction: a
    five-word opener over a five-line body ("a backend python test is failing:"),
    and one-line prompts whose first 140 characters are mostly a pasted URL, which
    `shorten_paths` leaves whole so it counts as a single word. Every one of the
    97 moves the same way — a real newest instruction published instead of an
    older one quoted in its place — and none moves the other.
    """
    rendered = _base_title(config, text, harness_prompts.INSTRUCTION_CAP_CHARS)
    if not rendered:
        return False
    # A harness control is not work, however it renders. `/clear` and `/login`
    # drive the session rather than describe it, and published in the labelled
    # slot they are indistinguishable from an instruction: 202 of 1,906 lines on
    # the local Claude corpus. The same predicate the observer's goal slot uses,
    # deliberately, because two primitives disagreeing about whether `/clear` is
    # an objective is the class of bug this shares with DRC-4265. Read off the
    # raw prompt, since only that says a command was a local one (DRC-4764).
    if harness_control_prompt(config, text):
        return False
    # A slash command names work by construction, however short. `/release` is
    # two words rendered and a whole instruction meant, and the word count is the
    # wrong instrument for the one prompt shape that is already explicit. A bare
    # SKILL invocation is the operator's intent and stays here — only the
    # measured control names above are refused.
    if rendered.startswith("/"):
        return True
    # `text`, not `rendered`: the count belongs on the whole prompt.
    # `bare_continuation` strips the wrapper tags itself, so the markup a
    # rendering would have removed is not counted either way.
    return not harness_prompts.bare_continuation(text)


def instruction_from(
    config: RuntimeConfig,
    prompt: tuple[str, float] | None,
    preamble: tuple[str, float] | None,
    older: tuple[str, float] | None,
    *,
    title_is_prompt: bool = False,
) -> dict[str, Any] | None:
    """Pick line 2 from the three candidates a reader produced.

    ``title_is_prompt`` is what separates the two harnesses. Codex's line 1 IS
    the newest prompt, so repeating it underneath says nothing and costs a row
    two lines; Claude's line 1 is a title generated from the opening prompt, so
    the newest prompt underneath it is the whole point. The flag is the caller's
    to set because only the caller knows what its own line 1 will hold.

    Deleting the flag and leaning on the frontend's own echo test was measured
    and rejected: it emits 213 further "asked" lines across the 458 local
    rollouts and `nextInstructionEchoes` suppresses all 213, including the 151
    whose line 1 was clipped at 80 characters — that function's ellipsis clause
    is written for exactly that case. Surfacing the withheld characters needs the
    frontend rule to change, not this one, and until it does the flag is the
    cheaper half of one policy rather than a duplicate of it.
    """
    if prompt is None:
        return None
    cap = harness_prompts.INSTRUCTION_CAP_CHARS
    text, at = prompt
    if states_work(config, text):
        if title_is_prompt:
            return None
        title = _base_title(config, text, cap)
        return harness_prompts.instruction_line("asked", title, at, source=unframed(text))
    for label, candidate in (("agent", preamble), ("earlier", older)):
        if candidate is not None:
            title = _base_title(config, candidate[0], cap)
            said = unframed(candidate[0])
            return harness_prompts.instruction_line(label, title, candidate[1], source=said)
    return None
