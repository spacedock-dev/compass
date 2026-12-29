"""Tell a prompt a person typed from text a harness, a command or Compass put there."""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Final

from .redaction import rows

# ---------------------------------------------------------------------------
# Harness-injected prompts
#
# A "user" record is not the same thing as an operator instruction. Every
# harness writes its own machinery into that channel — skill bodies, hook
# feedback, compaction summaries, subagent notifications — and a reader that
# treats those as things a person said reports the wrong goal, the wrong stage,
# and the wrong idea of who is waiting on whom.
#
# The lists below were derived rather than guessed, and
# `scripts/derive_prompt_shapes.py` is the code that derived them — kept, so a
# reviewer can re-run it against their own store rather than take these on
# trust. Every count below is one of its outputs, re-derived 2026-08-27; every
# entry carries one, and nothing without one is here.
#
# **Which records were counted**, because the two halves count different ones:
#
#   Codex   458 `rollout-*.jsonl` files. The user set counts LEADING tags over
#           the union of two populations — 1,007 `event_msg`/`user_message`
#           texts and 1,734 `response_item` message texts with `role: "user"`.
#           A union rather than a choice because the record shape moved mid-CLI,
#           and it DOUBLE-COUNTS: a build that writes both spells one prompt
#           twice, and 974 of the 1,007 `event_msg` prompts have a matching
#           `response_item`. So these are occurrences of a shape, not prompts.
#   Codex   1,826 `response_item` message texts with `role: "developer"`, for
#           the developer set below.
#   Claude  211,669 user-role texts across 3,774 transcripts matching the
#           collector's own glob.
#
# A live store only grows, so re-running the script produces slightly larger
# figures than these. What has to keep holding is the SHAPE of each claim — which
# tag leads, which never does, which population a count is over — not the digits.
#
# The two harnesses do not share a vocabulary, which is why there are two sets
# rather than one. Codex spells its injections with underscores
# (`<recommended_plugins>`) and Claude with hyphens (`<local-command-caveat>`);
# only five names appear in both. An unmeasured harness gets the union, because
# there is no evidence to narrow it and every name in either set is machinery no
# operator opens a prompt with.

# `<image>` is a WRAPPER, not a rejection. All 36 Codex records that open with
# one carry real operator text after it, so rejecting on the tag would drop
# genuine prompts. Claude spells the same thing in plain text, in three
# populations that behave differently and were once counted as one:
#
#   `[Image: source: /path/…]`  387 records, 387 of them nothing but markers
#   `[Image source: /path/…]`   9 records, all 9 nothing but markers
#   `[Image #1]`                135 records, 134 carrying operator text after it
#
# The first two reach the empty-after-stripping rejection; the third is why this
# is a wrapper at all, and why the separator is a character class rather than a
# literal colon — `#` follows a space, not a colon. The attribute matcher is
# loose because Codex writes `name=[Image #1]` unquoted, spaces and `#` and `]`
# included.
_PROMPT_IMAGE_WRAPPER_RE = re.compile(
    r"^\s*(?:<image\b[^>]*>\s*(?:</image>)?|\[Image[:\s][^\]]*\])\s*",
    re.IGNORECASE,
)

# Only a tag that opens the text, so prose merely containing markup later on is
# left alone. The trailing class separates `<skill>` from a sentence beginning
# "<3 this".
_PROMPT_LEADING_TAG_RE = re.compile(r"^</?([A-Za-z][A-Za-z0-9_-]*)[\s>/]")

# The slash-command tags — `<command-message>`, `<command-name>`,
# `<command-args>` — are deliberately absent from both sets. They WRAP the
# operator's intent rather than replacing it: a slash command is what the
# person asked for, spelled in the harness's own markup. `prompt_words.prompt_title`
# already owns rendering them, through a dedicated `_COMMAND_NAME_RE` /
# `_COMMAND_ARGS_RE` path that reads the bytes back out as
# `/claude-code-review 1287 - with a fresh pair of eyes...`, so rejecting them
# here would have left two primitives in one runtime disagreeing about the same
# record. Measured before removal: 1,493 of 15,109 `_turn_signal`-reachable
# Claude prompts carried a `<command-name>` with non-empty `<command-args>` and
# every one was rejected, which left 213 of 3,100 collector-gated sessions with
# no recoverable operator intent at all.
#
# The observed record's event builder (`message_events._instruction_event`)
# reads them through `prompt_words.command_direction`, which renders with
# `prompt_title` and refuses a local command and a `harness_control` name, so a
# skill command is a later direction and a person entry while `/clear` is
# neither. Before that it kept the record and published nothing from it, every
# line opening with `<` (DRC-4764). Compass's own command (`compass_command`) is
# neither as well: the reader asked Compass, so the parser refuses it as it
# refuses injected text.
#
# `<teammate-message>` stays listed, and the cost is accepted rather than
# overlooked: a message from another agent is not the operator's instruction,
# so the 563 sessions carrying one show nothing from it.

# Measured LEADING a Codex user-role record, over the union described above.
_CODEX_USER_TAGS = frozenset(
    {
        "recommended_plugins",  # 226
        "skill",  # 99
        "teammate-message",  # 90
        "environment_context",  # 42
        "subagent_notification",  # 36
        "task-notification",  # 34
        "local-command-stdout",  # 18
        "bash-input",  # 14
        "bash-stdout",  # 14
        "user_shell_command",  # 5
        "turn_aborted",  # 3 here, and 52 leading a developer-role record
        # 83 over a later local corpus (codex-cli 0.149 to 0.164), every one written by Codex:
        # 55 `source="user_goal"` lines restating a `/goal` action, 27 `source="goal"` goal
        # continuation instructions, 1 `source="daemon_recovery"`. The goal itself is published
        # as `session_goal` (`session_goals._codex_goal_event`).
        "codex_internal_context",
    }
)

# Measured in the same rollouts, but on a `developer`-role record rather than a
# user-role one. They are listed because the role a Codex build files an
# injection under has already moved once — `turn_aborted` appears under both —
# and the cost is asymmetric: an unlisted tag renders harness markup as a
# person's words, while a listed one that never arrives costs nothing.
#
# LEADING counts, which is the only kind that can make `injected_prompt` fire.
# These were containment counts before, and the difference is not cosmetic: two
# of the seven lead 0 records and can never fire at all, and reading a
# containment count as evidence for a leading rule is what hid
# `collaboration_mode` — 122 containments, 53 of them leading — until someone
# counted the two separately. The zero pair stays for the asymmetry above, but it
# is labelled rather than left looking measured.
_CODEX_DEVELOPER_TAGS = frozenset(
    {
        "permissions",  # 338
        "multi_agent_mode",  # 326
        "skills_instructions",  # 80
        "collaboration_mode",  # 53
        "app-context",  # 2
        "apps_instructions",  # 0 leading (281 contained) — defensive only
        "plugins_instructions",  # 0 leading (244 contained) — defensive only
    }
)

# Measured LEADING a Claude user-role record.
#
# Four of these nine — 1,917 of the 5,393 occurrences — sit on records
# `_turn_signal` already refuses, so they earn their place only on the readers
# that do not go through it (`message_records._message_from` is the one that matters).
# The overlap is marked per entry rather than pruned: the two predicates answer
# different questions, and a name dropped here because one caller happens to
# reject it would silently un-reject it for the other.
_CLAUDE_USER_TAGS = frozenset(
    {
        "task-notification",  # 1804
        "teammate-message",  # 1184
        "local-command-caveat",  # 1065, all refused by `_turn_signal`
        "local-command-stdout",  # 621, all refused by `_turn_signal`
        "bash-input",  # 242
        "bash-stdout",  # 241
        "system-reminder",  # 227, 223 of them refused by `_turn_signal`
        # The fourth refused entry, and the header's total needs it: 1,065 + 621
        # + 223 + 8 = 1,917.
        "channel",  # 8, all refused by `_turn_signal` — a Slack-plugin envelope
        "local-command-stderr",  # 1
    }
)

_INJECTED_TAGS = {
    "codex": _CODEX_USER_TAGS | _CODEX_DEVELOPER_TAGS,
    "claude": _CLAUDE_USER_TAGS,
}
_ANY_INJECTED_TAG = frozenset[str]().union(*_INJECTED_TAGS.values())

# Injections no tag regex can reach, because the harness writes them as prose.
# Shared across harnesses rather than split: two were measured in both corpora,
# none of the rest is a phrase an operator opens a prompt with, so splitting
# would buy nothing and would make a harness that borrows another's wording
# silently wrong.
_INJECTED_PROMPT_PREFIXES = (
    "# AGENTS.md instructions",  # codex 165
    "Analyze this conversation and determine",  # claude 1084
    "Another Claude session sent a message:",  # codex 130, claude 645
    "Base directory for this skill:",  # claude 3057
    "Caveat: The messages below were generated by the user while running",  # claude 43
    "Stop hook feedback:",  # claude 581
    "This session is being continued from a previous conversation",  # claude 356
    "[Request interrupted by user",  # codex 4, claude 297
    "[external_agent_tool_result]",  # codex 4
)

# Matched whole rather than as a prefix. All 97 occurrences over the Claude
# population above are exactly this word, and as a prefix it would reject
# "Warmup the cache before the run", which is an operator saying something.
#
# Subagent-only: all 97 are `isSidechain` records, 0 arrive on a Codex rollout,
# and `_turn_signal` already refuses 12 of the 97. So the rule matters to the
# readers that see a subagent's own transcript and to nothing else.
_INJECTED_PROMPTS = frozenset({"Warmup"})


# Trimmed off both ends before anything is matched against the vocabularies.
# `str.strip()` removes whitespace and NONE of these is whitespace to Python, so
# a single U+FEFF in front of `<system-reminder>` defeated the leading-tag regex,
# the prose prefixes and the whole-body set — all three branches of
# `injected_prompt` at once, and it is the one degenerate class that fails OPEN:
# the answer becomes "the operator said this", and harness machinery is published
# as a goal. `safe_text` strips most of the same set, but it runs after this on
# every path that reads a prompt.
#
# The set is whitespace, the zero-width space, the directional marks and the bidi
# ranges, plus U+2060 and U+FEFF: both are invisible joiners no prompt
# legitimately opens with. U+200C and U+200D stay out for the reason
# `_UNSAFE_CHARS` gives — they are orthographic.
_PROMPT_TRIM_CLASS = "\\s\\ufeff\\u200b\\u2060\\u200e\\u200f\\u202a-\\u202e\\u2066-\\u2069"
_PROMPT_TRIM_RE = re.compile(f"^[{_PROMPT_TRIM_CLASS}]+|[{_PROMPT_TRIM_CLASS}]+$")


def strip_prompt_wrappers(text: str) -> str:
    """Peel the harness's image markers off the front of a user prompt.

    Repeatedly, because one message can carry several screenshots and each
    arrives as its own marker. What is left is either the operator's own words
    or nothing at all.
    """
    stripped = _PROMPT_TRIM_RE.sub("", text)
    while True:
        shorter = _PROMPT_TRIM_RE.sub("", _PROMPT_IMAGE_WRAPPER_RE.sub("", stripped, count=1))
        if shorter == stripped:
            return stripped
        stripped = shorter


# Claude Code 2.1.305 stores a paste in the user record's content string as
# `\n\n<pasted_content id="N">\nTEXT\n</pasted_content>\n`, with whatever the reader typed around
# it. Only the two tags are the harness's; the text between them is the reader's, or Compass's for
# a correction pasted back. The attribute list is matched loosely because the shape is measured,
# not documented, and a tag name that only begins the same (`pasted_contents`) is another tag.
_PASTE_TAG_RE = re.compile(r"</?pasted_content(?:\s[^<>]*)?>")


def strip_paste_wrapper(text: str) -> str:
    """The text with the harness's paste tags taken off, trimmed as `strip_prompt_wrappers` does.

    Two readers hold the same rule: what the page quotes of a direction, and the digest that
    recognises a correction pasted back, so a wrapper never reaches either.
    """
    return _PROMPT_TRIM_RE.sub("", _PASTE_TAG_RE.sub("", text))


# Compass's own command, typed. Claude Code 2.1.318 writes it as one string opening with
# `<command-message>` and naming the skill in `<command-name>`, headless and interactive alike
# (docs/captures/claude/skill-action-shapes-2.1.318-macos.jsonl). Keyed on that name and never on
# `attributionSkill`: after the model starts the skill itself, that field stays on the agent's
# later work in the same turn, so it cannot say where Compass's turn ends.
COMPASS_COMMAND: Final = "/compass:compass"
_COMMAND_NAME_FIELD_RE = re.compile(r"<command-name>\s*(.*?)\s*</command-name>", re.DOTALL)


_CODEX_COMPASS_ACTIONS: Final = frozenset(
    {
        "summary",
        "summary update",
        "summary again",
        "summaries off",
        "goal",
        "project",
        "sessions",
        "sessions waiting",
        "drift",
        "drift again",
        "monitor on",
        "monitor off",
        # Refused in Codex, and still said to Compass and not to the agent.
        "auto-steer on",
        "auto-steer ask",
        "auto-steer finish",
        "auto-steer keep",
        "auto-steer now",
        "auto-steer cancel",
        "auto-steer off",
        "pause",
    }
)


_CODEX_IMAGE_OPEN_RE = re.compile(r'<image name=\[Image #[1-9][0-9]*\] path="[^"\r\n]+">')


def codex_compass_action(content: Any) -> str | None:
    """The closed action of a whole typed `$compass <closed action>` in Codex's user text.

    Spaces and letter case are folded, as the typed guard folds them; None for anything else.

    CLI 0.167.0 exec records no skill marker: both captured user shapes carry text blocks
    (docs/captures/codex/skill-action-shapes-0.167.0-macos.jsonl). Read their complete original
    text, before redaction or clipping can turn a prose mention into a whole command. Case and
    whitespace follow the typed guard; action names follow the skill's Terminal actions table.
    The image companion capture (skill-action-image-shapes-0.167.0-macos.jsonl beside it)
    supplies image blocks and exact harness wrapper forms to ignore. Only one text block may
    remain; extra text is a direction. This recognises a user message only, never the agent's
    turn or its output.
    """
    if isinstance(content, str):
        text = content
    elif isinstance(content, list) and content:
        texts = []
        for block in content:
            if not isinstance(block, dict):
                return None
            kind = block.get("type")
            if kind in ("input_image", "local_image"):
                continue
            if kind not in ("input_text", "text") or not isinstance(block.get("text"), str):
                return None
            value = block["text"]
            if value == "</image>" or _CODEX_IMAGE_OPEN_RE.fullmatch(value):
                continue
            texts.append(value)
        if len(texts) != 1:
            return None
        text = texts[0]
    else:
        return None
    folded = " ".join(text.split()).casefold()
    action = folded[len("$compass ") :] if folded.startswith("$compass ") else ""
    return action if action in _CODEX_COMPASS_ACTIONS else None


def codex_compass_command(content: Any) -> bool:
    """A whole typed `$compass <closed action>` in Codex's ordinary user text.

    CLI 0.167.0 exec records no skill marker: both captured user shapes carry text blocks
    (docs/captures/codex/skill-action-shapes-0.167.0-macos.jsonl). `codex_compass_action` holds
    the reading of their complete original text.
    """
    return codex_compass_action(content) is not None


def compass_command(text: object) -> bool:
    """Whether a user record's text is the reader typing Compass's own command, any action.

    The reader asked Compass, not the agent, so it is not the reader's message to the session:
    it publishes no entry and is no prompt to adopt, offer or show as the last one. Prose naming
    the command, a project skill called `compass` and another plugin's skill are not it.
    """
    if not isinstance(text, str) or not text.lstrip().startswith("<command-message>"):
        return False
    name = _COMMAND_NAME_FIELD_RE.search(text)
    return name is not None and name.group(1) == COMPASS_COMMAND


def peer_prompt(record: Any) -> tuple[str, str] | None:
    """A message another local Claude Code session sent this one, as (text, sender), or None.

    Only the captured shape of a verified local peer: a main-thread `user` record marked
    `isMeta` whose `origin` has kind `peer`, `verifiedLocal` true, and a string `body` and
    `name` (docs/captures/claude/peer-message-shapes-2.1.337-macos.jsonl). `body` is the text
    the sending session wrote, without the envelope or the harness lines around it, and `name`
    is that session's name. The reader typed none of it, so this is never a person's prompt:
    `_turn_signal` still refuses the record, and only the first-prompt read takes it, under
    a sender
    ([DEC-22](docs/design-reading-a-session.md#amended-2026-12-07-owner-a-message-another-session-sent-may-draft-the-goal)).
    """
    if (
        not isinstance(record, dict)
        or record.get("type") != "user"
        or record.get("isMeta") is not True
        or record.get("isSidechain") is True
    ):
        return None
    origin = record.get("origin")
    if (
        not isinstance(origin, dict)
        or origin.get("kind") != "peer"
        or origin.get("verifiedLocal") is not True
    ):
        return None
    body, name = origin.get("body"), origin.get("name")
    if not isinstance(body, str) or not isinstance(name, str):
        return None
    body, name = body.strip(), " ".join(name.split())
    # A name with nothing visible in it (only format or control characters) names no one.
    if not body or not any(unicodedata.category(c)[0] not in "CZ" for c in name):
        return None
    return body, name


def injected_prompt(text: str, harness: str) -> bool:
    """Is this user-record text the harness talking, rather than the operator?

    True means the record is machinery: a skill body, a hook's feedback, a
    compaction summary, an envelope around something else. Callers use it to
    decide what may stand in for a person's intent, so a false positive costs a
    real prompt and a false negative reports markup as a goal.

    `observer._is_generic_opener` asks the same question of a different thing —
    a real user message that states no goal — and keeps its own short list. The
    two are deliberately disjoint and deliberately separate; that function's
    docstring owns why.
    """
    body = strip_prompt_wrappers(text)
    if not body:
        return True
    tag = _PROMPT_LEADING_TAG_RE.match(body)
    if tag:
        return tag.group(1).casefold() in _INJECTED_TAGS.get(harness, _ANY_INJECTED_TAG)
    return body in _INJECTED_PROMPTS or body.startswith(_INJECTED_PROMPT_PREFIXES)


# ---------------------------------------------------------------------------
# The instruction line
#
# Widths first, in one place, because they were in two and drifted: the 80 was
# applied inside `codex_transcripts.analyze_codex_transcript` and the 140 at
# `collectors/codex.py`, so no reader could see both at once.
#
# 140 is the width `last_prompt` has always been clipped to and is kept rather
# than rederived; 80 is the width `prompt_words.prompt_title` already defaults to.
PROMPT_TITLE_CAP_CHARS: Final = 80
LAST_PROMPT_CAP_CHARS: Final = 140
# The line-2 cap. It lives here rather than in `config` because the width is not
# a tuning knob — it is the same untrusted-text bound `last_prompt` carries, on a
# field published beside it — and `config.py` is a documented merge hotspot.
INSTRUCTION_CAP_CHARS: Final = 140

# Lexicon of low-content tokens that appear in prompts that carry no work.
# Extracted from 293 hand-reviewed distinct short prompts in a corpus of 3,774
# Claude transcripts and 458 Codex rollouts, measured 2026-08-27. Words that
# appeared ONLY in "bare continuations" — prompts where the operator told the
# agent to proceed without stating new work — were kept; words that appeared in
# ANY contentful short prompt were rejected, which eliminated false positives like
# "ready" (contentful: "ready to review PR #123") and "run" (contentful: "run the
# integration tests").
#
# A prompt reads as a bare continuation when ALL its tokens (first line only,
# lowercased, stripped of punctuation) appear in this set AND it contains ≤8
# tokens. Both conditions are required: "better" alone would reject prompts about
# code changes, and "better this way than that way" would accept a pasted quote
# that names a choice. The 8-token cap is the one threshold set by data: 924 of
# 925 mid-flight continuation prompts have ≤8 tokens; 402 contentful prompts
# exceed it, with the shortest at 9.
#
# Char counts and word counts alone were measured and rejected: <40 chars would
# replace 402 good lines to fix 81 bad ones. The vocabulary replaces 81 bad ones
# and 9 good ones (98.9% precision, 91.2% recall among the hand-reviewed set).
_CONTINUATION_VOCABULARY: Final = frozenset(
    {
        "yes",
        "yeah",
        "yep",
        "ya",
        "y",
        "no",
        "nope",
        "ok",
        "okay",
        "k",
        "sure",
        "fine",
        "cool",
        "great",
        "nice",
        "perfect",
        "awesome",
        "please",
        "thanks",
        "thank",
        "you",
        "thx",
        "continue",
        "continuing",
        "proceed",
        "proceeding",
        "execute",
        "executing",
        "go",
        "going",
        "ahead",
        "run",
        "start",
        "do",
        "doit",
        "it",
        "this",
        "that",
        "these",
        "those",
        "them",
        "all",
        "both",
        "again",
        "more",
        "next",
        "now",
        "then",
        "and",
        "or",
        "so",
        "approve",
        "approved",
        "approval",
        "accept",
        "accepted",
        "confirm",
        "confirmed",
        "confirmation",
        "looks",
        "look",
        "sounds",
        "sound",
        "good",
        "better",
        "right",
        "correct",
        "im",
        "i",
        "m",
        "am",
        "is",
        "are",
        "was",
        "were",
        "be",
        "lets",
        "let",
        "s",
        "us",
        "we",
        "keep",
        "carry",
        "on",
        "forward",
        "try",
        "retry",
        "rerun",
        "re",
        "same",
        "as",
        "before",
        "option",
        "a",
        "b",
        "c",
        "d",
        "e",
        "1",
        "2",
        "3",
        "4",
        "5",
        "6",
        "7",
        "8",
        "9",
        "0",
        "of",
        "course",
        "with",
        "the",
        "your",
        "my",
        "agree",
        "agreed",
        "send",
        "sent",
        "post",
        "posted",
        "push",
        "pushed",
        "ship",
        "shipped",
        "sequence",
        "subagent",
        "driven",
        "ultrathink",
        "ultracode",
        "hi",
        "hello",
        "hey",
    }
)

_CONTINUATION_PUNCT_RE: Final = re.compile(r"[^a-z0-9']+")


def bare_continuation(text: str) -> bool:
    """Does this prompt carry an instruction, or only tell the agent to go on?

    True for "proceed" and "yes, do that"; false for "resolve the blocker and
    create the pr". Callers use it to decide whether a labelled second line
    earns its space, never to replace what the operator actually said.

    Give it a RENDERED line, not a raw record. A slash command arrives as sixty
    characters of markup that counts as six words and reads as a continuation,
    while the line a person sees is `/burndown DRC-4266 and the board`.
    `prompt_words.states_work` is the pairing that gets this right.

    Measured on 3,774 Claude transcripts and 458 Codex rollouts, 2026-08-27:
    the vocabulary-based approach rejects 81 bare continuations (91.2% recall) and
    9 contentful prompts (98.9% precision), against 58 contentful false negatives
    for a word-count threshold.
    """
    stripped = strip_prompt_wrappers(text)
    # First line only, because a multi-line continuation might have detail below
    # the headline — "yes\n details here" — and the count should ignore it.
    first_line = stripped.split("\n")[0]
    # Tokens are case-insensitive and stripped of non-alphanumeric chars (except
    # apostrophes, which are orthographic in contractions).
    tokens = [w for w in _CONTINUATION_PUNCT_RE.split(first_line.lower()) if w]
    if not tokens:
        return True
    # All tokens must be in the vocabulary AND count must be ≤8.
    return len(tokens) <= 8 and all(w in _CONTINUATION_VOCABULARY for w in tokens)


# A rendered directive that is one slash-command token and nothing else. The
# name is matched against the set below; the shape only isolates it.
_BARE_COMMAND_RE = re.compile(r"^/([A-Za-z0-9][A-Za-z0-9:._-]*)$")

# Slash commands that drive the harness rather than the work, with their
# occurrence counts as the last published goal in the local corpus. Shared
# across harnesses rather than split per harness, on the same reasoning as the
# injected-prose prefixes above: `clear` and `login` were measured in both, and
# none of the rest is a name one harness could mean differently.
_HARNESS_CONTROL_COMMANDS: Final = frozenset(
    {
        "add-dir",  # claude 2
        "clear",  # claude 72, codex 1
        "context",  # claude 2
        "exit",  # claude 7
        "insights",  # claude 1
        "login",  # claude 70, codex 3
        "mcp",  # claude 11
        "model",  # claude 5
        "plugin",  # claude 21
        "reload-plugins",  # claude 7
        "reload-skills",  # claude 1
        "stickers",  # claude 1
    }
)


def harness_control(rendered: str | None) -> bool:
    """Whether a *rendered* directive drives the harness rather than the work.

    Applied to what `prompt_words.prompt_title` produces, not to the raw record:
    the raw spelling is `<command-name>/clear</command-name>` and the value
    actually published is `/clear`, so a predicate reading the raw text never
    meets the one the page shows.

    A measured name list and NOT the structural rule "a bare command carries no
    arguments, so it carries no goal". That rule was checked against the same
    corpus and is wrong: bare-command goals are also skill invocations —
    `/create-pr`, `/security-review` — and a skill invoked with no arguments is
    exactly what the operator asked for. Compass's own `/compass:compass` was the
    third example until 2026-11-05: it asks Compass, not the agent, and
    `compass_command` now keeps it out of every surface without making it a
    control, so a goal still drafts from the prompt after it. Argument-carrying
    commands are untouched either way; `prompt_title` renders those as
    `/code-review 1287 with fresh eyes`, which never matches here.

    Lives in `harness_prompts` rather than in any caller because three surfaces publish
    the same reading of the same directive: `observer.py` picks a session goal,
    `prompt_words.states_work` picks the instruction line beneath a session
    title, and `prompt_words.command_direction` decides whether a command is a
    direction in the observed record. None of them calls this directly: they
    ask `prompt_words.harness_control_prompt`, which reads the raw record for a
    local command first and comes here for the name (DRC-4764). Separate lists
    would be chances to disagree about whether `/clear` is an objective.
    """
    match = _BARE_COMMAND_RE.match(rendered or "")
    return match is not None and match.group(1).casefold() in _HARNESS_CONTROL_COMMANDS


def instruction_line(
    label: str,
    text: str | None,
    at: float | None,
    *,
    limit: int = INSTRUCTION_CAP_CHARS,
    source: str | None = None,
) -> dict[str, Any] | None:
    """One published line-2 reading, bounded, or nothing.

    ``source`` is the prompt ``text`` was made from, when that is not ``text`` itself.

    ``label`` is what the page prefixes the line with — the reason a stale or
    second-hand line is survivable at all — so a reading with no label is not
    published. ``at`` is the record's own stamp; the page renders the age from
    it, and 0 means unstamped rather than "now".

    The bound is the cap plus one because `prompt_words.clip` appends its ellipsis
    AFTER cutting to the cap, so a clipped title is cap + 1 characters and a
    scrub at the cap takes the `…` back off — 29 of 1,906 published Claude lines
    ended in an unmarked mid-token cut that way. `safe_text` only ever shortens,
    so this cannot truncate what rendering already bounded. The same reasoning,
    and the same `+ 1`, guards line 1 in `codex_transcripts.codex_instruction`.
    """
    bounded = rows._base_text(text, limit + 1).strip()  # noqa: SLF001
    if not bounded or not label:
        return None
    bounded = rows.HEADERS.cover(bounded, source or str(text))
    return {"label": label, "text": bounded, "at": at if at and at > 0 else 0}
