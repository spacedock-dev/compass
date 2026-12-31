"""One transcript record as a message: who wrote it, its words, and what is not a message."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from . import harness_prompts, prompt_words, records
from . import io as runtime_io

if TYPE_CHECKING:
    from .config import RuntimeConfig


# Harness-owned context records that Codex serializes with role=user. Their
# role is transport shape, not operator authorship. The wrapper names are the
# closed tags observed in the live interface; an unknown wrapper remains a
# user-role message rather than being silently discarded.
_META_USER_PREFIXES = (
    "<environment_context>",
    "<permissions instructions>",
    "<skills_instructions>",
    "<apps_instructions>",
    "<plugins_instructions>",
    "<recommended_plugins>",
    "# agents.md instructions for ",
)


# `type: "message"` is Pi's shape, OMP's and Droid's, and `_parse_message_record`
# deliberately takes no harness parameter (the shapes below are disjoint across
# the whole local corpus, so the union needs no gate). That leaves the shared
# shape with no single name to hand the injected-tag lookup, which is exactly
# the case `harness_prompts.injected_prompt` documents: a harness it has no measured
# vocabulary for gets the union of every measured set.
#
# So this value is deliberately NOT a key of `harness_prompts._INJECTED_TAGS`, and the
# dict miss is the mechanism rather than an accident. The Droid half of the name
# is aspirational: `resolve_transcript` answers for claude, codex, pi and omp only, so
# no Droid transcript reaches this module today.
_SHARED_MESSAGE_HARNESS = "pi-or-droid"


def _blocks_carry_tool_result(content: Any) -> bool:
    """Whether a content list holds a tool_result block, in either spelling.

    Claude and Pi write ``type: "tool_result"``; Codex writes the same echo as a
    ``function_call_output`` payload, which never reaches here because it is not
    a ``message``. A user turn carrying one is a system echo, not a directive.
    """
    return isinstance(content, list) and any(
        isinstance(block, dict) and block.get("type") == "tool_result" for block in content
    )


def _redacted_message_content(value: Any, depth: int = 0) -> Any:
    """Redact before extract_text can cut a credential into an unrecognizable prefix."""
    if depth > 4:
        return None
    if isinstance(value, str):
        return prompt_words.redact_command_framing(value)
    if isinstance(value, list):
        return [_redacted_message_content(item, depth + 1) for item in value]
    if isinstance(value, dict):
        return {
            key: _redacted_message_content(value[key], depth + 1)
            for key in ("text", "content", "message", "prompt", "value")
            if key in value
        }
    return None


def _is_codex_compass_command(role: Any, content: Any, harness: str) -> bool:
    """Recognize a typed user action before text extraction or redaction."""
    return role == "user" and harness == "codex" and harness_prompts.codex_compass_command(content)


@dataclass
class Extraction:
    """Private to the reader asking whether the record supplied all its words."""

    cut: bool = False


def _message_from(
    role: Any,
    content: Any,
    harness: str,
    cap: int,
    *,
    paste_tags: bool = False,
    extraction: Extraction | None = None,
) -> dict[str, str] | None:
    """The (role, text) pair for one already-unwrapped message, or None.

    The one place the injected-shape rejection is applied, so every harness arm
    below gets it. Without it, teaching the parser the Claude and Codex shapes
    would publish a harness's own machinery as the operator's goal on 51.6% of
    Codex rollouts and 62.5% of Claude sessions — a confident wrong answer where
    there is a silent sentinel today, which is the worse of the two failures.

    `paste_tags` keeps the harness's paste tags in the words, for the one reader that needs the
    text as it was before they were taken off (`message_events._instruction_event`'s fact id).

    `cap` is `observer_model_context_chars` and not `extract_text`'s own default,
    because the block half scans this text for an indicator ANYWHERE in it rather
    than reading its opening. On the bare-string harnesses (Pi and Droid, whose
    content is a string and not a list of blocks) the 2,000-character default put
    an indicator past that offset out of reach and the block came back empty,
    with nothing on the panel saying so. The bound this passes is the one the
    module already vouches for on the value it hands the caller.
    """
    if role not in ("user", "assistant"):
        return None
    if _blocks_carry_tool_result(content) or _is_codex_compass_command(role, content, harness):
        return None
    # A run of spaces can straddle the bound. Measure before trimming it or
    # removing paste wrappers, and never let the lookahead into the message.
    prefix = records.extract_text(
        _redacted_message_content(content), cap=cap + int(extraction is not None)
    )
    if extraction is not None:
        extraction.cut = len(prefix) > cap
    text = prefix[:cap].strip()
    if not text:
        return None
    if role == "assistant":
        return {"role": "assistant", "text": text}
    # The operator's own words, with the harness's image markers peeled off the
    # front — `strip_prompt_wrappers` is what makes `[Image #1] fix the build`
    # publishable as a goal rather than as a marker. A paste's tags come off first
    # (DRC-4920), so what a direction quotes is the pasted words, never the wrapper.
    body = harness_prompts.strip_prompt_wrappers(
        text if paste_tags else harness_prompts.strip_paste_wrapper(text)
    )
    # The reader typing Compass's own command asked Compass, not the session: like a harness
    # control's message it publishes nothing, here so every reader of the reader's words agrees.
    if (
        not body
        or harness_prompts.injected_prompt(text, harness)
        or harness_prompts.compass_command(text)
    ):
        return None
    return {"role": "user", "text": body}


def _message_record_source(record: Any) -> tuple[Any, Any, str] | None:
    """The native role/content/harness before text extraction or redaction.

    Keep structural eligibility shared with ordinary admission. Claude sidechain
    and meta records are the harness's/child's words, not the parent's message.
    """
    if not isinstance(record, dict):
        return None
    record_type = record.get("type")
    if record_type == "message":
        message = records.message_dict(record)
        # OMP files a prompt its own agent or extension wrote under the user role, and says so.
        written = message.get("role") == "user" and message.get("attribution") == "agent"
        role = None if written else message.get("role")
        return role, message.get("content"), _SHARED_MESSAGE_HARNESS
    if record_type in ("user", "assistant"):
        if record.get("isSidechain") or record.get("isMeta"):
            return None
        message = records.message_dict(record)
        return message.get("role") or record_type, message.get("content"), "claude"
    if record_type == "response_item":
        payload = records.as_dict(record.get("payload"))
        if payload.get("type") == "message":
            return payload.get("role"), payload.get("content"), "codex"
    return None


def message_record_role(record: Any) -> str | None:
    """Potential message authorship without inspecting, joining or masking text."""
    source = _message_record_source(record)
    if (
        source is None
        or source[0] not in ("user", "assistant")
        or _blocks_carry_tool_result(source[1])
    ):
        return None
    return str(source[0])


def _parse_message_record(
    record: Any, cap: int, *, paste_tags: bool = False, extraction: Extraction | None = None
) -> dict[str, str] | None:
    """One (role, text) pair from a JSONL message record, or None.

    Three record shapes, additively: ``type: "message"`` with a nested
    ``message.role`` (Pi, OMP and Droid), ``type: "user"``/``"assistant"`` (Claude),
    and ``type: "response_item"`` with ``payload.type == "message"`` (Codex).
    Requiring the first alone is what returned zero messages on 3,769 of 3,769
    local Claude transcripts and 457 of 457 Codex rollouts.

    No ``harness`` parameter, and that is a measurement rather than a shortcut:
    the three shapes are disjoint over the whole local corpus (0 of 457 Codex
    and 0 of 600 Claude files carry a top-level ``type == "message"``; Codex
    carries no ``user``/``assistant`` record and Claude no ``response_item``),
    and this function has one call chain in which the caller has already
    resolved a single file for a single requested harness.

    Guards every field the way the collectors guard theirs: untyped JSON from
    disk.
    """
    source = _message_record_source(record)
    if source is None:
        return None
    role, content, harness = source
    return _message_from(role, content, harness, cap, paste_tags=paste_tags, extraction=extraction)


def parse_message_record(
    record: Any,
    cap: int = records.EXTRACT_TEXT_CAP_CHARS,
) -> dict[str, str] | None:
    """Public bounded parser used by the semantic event reader."""
    return _parse_message_record(record, cap)


# Where the reader's words came from, for the two Claude Code records that carry them with no
# user turn. Each is the evidence's own source label, so a reading and a reviewer can tell the
# reader's message at the prompt from one the agent took in mid-turn.
MID_TURN_SOURCE = "message the reader sent while the agent worked"
ANSWER_SOURCE = "reader's answer to the agent's question"


def _queued_prompt_text(prompt: Any) -> str:
    """The words of a queued prompt: a string, or text blocks beside pasted images.

    A pasted image rides in the same list as base64 bytes. Only its `text` blocks are the
    reader's words, and the bytes are never read.
    """
    if isinstance(prompt, str):
        return prompt
    if not isinstance(prompt, list):
        return ""
    return "\n".join(
        block["text"]
        for block in prompt
        if isinstance(block, dict)
        and block.get("type") == "text"
        and isinstance(block.get("text"), str)
    )


def _queued_attachment(record: dict[str, Any]) -> dict[str, Any] | None:
    if record.get("type") != "attachment" or record.get("isSidechain"):
        return None
    attachment = records.as_dict(record.get("attachment"))
    if (
        attachment.get("type") != "queued_command"
        or attachment.get("commandMode") != "prompt"
        or records.as_dict(attachment.get("origin")).get("kind") != "human"
    ):
        return None
    return attachment


def _absorbed_message(
    record: dict[str, Any], cap: int, extraction: Extraction | None
) -> dict[str, str] | None:
    """The reader's message the agent took in mid-turn, from its `queued_command` attachment.

    Claude Code gives a message sent while a turn runs to the model inside a tool result, so the
    transcript holds no user turn for it. The attachment is the record that names its sender:
    `origin.kind` is `human` for the reader and `task-notification` for a finished background
    task, and the queue carries both. Two-thirds of the `absorbed_mid_turn` removals measured
    were the second, so the `queue-operation` rows alone would count the harness as the reader.
    `commandMode` must be `prompt` for the same reason: it is the reader's words, not a command.
    """
    attachment = _queued_attachment(record)
    if attachment is None:
        return None
    message = _message_from(
        "user", _queued_prompt_text(attachment.get("prompt")), "claude", cap, extraction=extraction
    )
    return None if message is None else {**message, "source": MID_TURN_SOURCE}


# The agent's own label on the option it preferred, appended to the option's label
# ("Same folder in its checkout (Recommended)"). A reader who picks it gave the option, not the
# agent's advice, so the marker comes off before the words are quoted or sent. A multiple-choice
# answer is one comma-joined string, so the marker also ends every option before a comma.
_RECOMMENDED_MARKER = re.compile(r"\s*\(recommended\)(?=\s*(?:,|$))", re.IGNORECASE)


def _answer_text(answer: Any) -> str:
    if isinstance(answer, str):
        return _RECOMMENDED_MARKER.sub("", answer.strip()).strip(" ,")
    if isinstance(answer, list):
        return ", ".join(text for item in answer if (text := _answer_text(item)))
    return ""


def question_result(record: Any) -> dict[str, Any] | None:
    """`toolUseResult` of the question tool's own result, or None for any other record.

    `questions` and `answers` are only fields, and a record the reader typed or another tool
    wrote can carry them. What marks the tool's result is the whole shape: a user record whose
    content holds a successful `tool_result` block, whose questions each offer options, and whose
    answers are keyed by the text of a question that same result asked. The record names its
    tool nowhere (the result's own sentence differs across Claude Code versions), and the call
    sits in an earlier record this per-record reader never holds.
    """
    if (
        not isinstance(record, dict)
        or record.get("type") != "user"
        or record.get("isSidechain")
        or record.get("isMeta")
    ):
        return None
    content = records.message_dict(record).get("content")
    if not isinstance(content, list) or not any(
        isinstance(block, dict) and block.get("type") == "tool_result" and not block.get("is_error")
        for block in content
    ):
        return None
    result = record.get("toolUseResult")
    if not isinstance(result, dict) or not isinstance(result.get("questions"), list):
        return None
    answers = result.get("answers")
    asked = {
        question["question"]
        for question in result["questions"]
        if isinstance(question, dict)
        and isinstance(question.get("question"), str)
        and isinstance(question.get("options"), list)
    }
    if not isinstance(answers, dict) or not asked or not set(answers) <= asked:
        return None
    return result


def answer_text_chars(record: Any) -> int:
    """The characters of the reader's words an answer record holds: each answer and each note.

    The press refuses a message too long to redact, and an answer's words sit in `toolUseResult`
    beside a `tool_result` block that carries no `text`, so a guard counting `message.content`
    alone reads every answer as empty.
    """
    result = question_result(record)
    if result is None:
        return 0
    annotations = records.as_dict(result.get("annotations"))
    notes = (records.as_dict(item).get("notes") for item in annotations.values())
    return sum(len(_answer_text(answer)) for answer in result["answers"].values()) + sum(
        len(note.strip()) for note in notes if isinstance(note, str)
    )


def _answer_message(
    record: dict[str, Any], cap: int, extraction: Extraction | None
) -> dict[str, str] | None:
    """The reader's answer to the agent's multiple-choice question, from the tool's result.

    `toolUseResult.answers` maps each question's text to what the reader chose or typed, and is
    empty when the question timed out or was declined, which leaves no words to read. Each
    line is the question's `header`, the agent's one-word label for what was asked, then the
    answer, so a bare option label such as "Defer to a follow-up" does not stand alone as an
    instruction. The question's own text and every option's `preview` are the agent's words and
    stay out, and so is the `(Recommended)` the agent put on an option. The reader's `notes` on
    an answer are theirs and go in. Only the question tool's own result is read
    (`question_result`).
    """
    result = question_result(record)
    if result is None:
        return None
    headers = {
        question["question"]: question["header"]
        for question in result["questions"]
        if isinstance(question, dict)
        and isinstance(question.get("question"), str)
        and isinstance(question.get("header"), str)
    }
    annotations = records.as_dict(result.get("annotations"))
    lines: list[str] = []
    for asked, given in result["answers"].items():
        answer = _answer_text(given)
        if not answer:
            continue
        header = headers.get(asked, "").strip()
        line = f"{header}: {answer}" if header else answer
        notes = records.as_dict(annotations.get(asked)).get("notes")
        if isinstance(notes, str) and notes.strip():
            line = f"{line} ({notes.strip()})"
        lines.append(line)
    if not lines:
        return None
    # The text reaches `_message_from` as a string, so its tool-result guard does not apply.
    message = _message_from("user", "; ".join(lines), "claude", cap, extraction=extraction)
    return None if message is None else {**message, "source": ANSWER_SOURCE}


def reader_record_candidate(record: Any) -> bool:
    """Whether native structure can carry a reader message, before text work."""
    return isinstance(record, dict) and (
        message_record_role(record) == "user"
        or _queued_attachment(record) is not None
        or question_result(record) is not None
    )


def parse_reader_record(
    record: Any,
    cap: int = records.EXTRACT_TEXT_CAP_CHARS,
    *,
    paste_tags: bool = False,
    extraction: Extraction | None = None,
) -> dict[str, str] | None:
    """`parse_message_record`, and the two records that carry the reader's words with no turn.

    A message sent mid-turn and an answer to the agent's question. Kept apart from
    `parse_message_record` because that one also picks the session's goal, and a direction the
    agent took in mid-turn must not move a goal the reader set at the prompt. The two extra
    shapes carry a `source` label; an ordinary user turn carries none.
    """
    message = _parse_message_record(record, cap, paste_tags=paste_tags, extraction=extraction)
    if message is not None or not isinstance(record, dict):
        return message
    return _absorbed_message(record, cap, extraction) or _answer_message(record, cap, extraction)


def reader_source_content(record: Any) -> Any:
    """What a mid-turn message or an answer holds of the reader's, for a source fingerprint.

    None for any other record. The ordinary message's content is already what a fingerprint
    reads, but these two carry theirs outside `message.content`, so one that read only that
    would give every mid-turn message the same fingerprint.
    """
    if not isinstance(record, dict):
        return None
    attachment = records.as_dict(record.get("attachment"))
    if attachment.get("type") == "queued_command":
        return attachment.get("prompt")
    result = question_result(record)
    if result is not None:
        return [result["answers"], result.get("annotations")]
    return None


def _dedup_key(record: dict[str, Any]) -> str:
    """The record's own identity, or empty when it carries none.

    Not ``record["id"]``, which is what this read before: **0 of 8,312 Claude
    and 0 of 14,389 Codex records carry a top-level ``id``**, so the key
    degraded silently to the message text and a prompt repeated verbatim later
    in the session kept its first, oldest position. Claude spells it ``uuid``
    and Codex ``payload.id``; Pi and Droid do spell it ``id``.

    Empty is a real answer and not a failure: ``payload.id`` is absent on 500 of
    the 655 Codex user-message records (76.3%) the DISJOINT windows this module
    now cuts return, measured over the whole local rollout store. The count
    matters less than the instrument: the same measurement on the old
    ``head + read_tail`` concatenation gives 599 of 785, and the surplus is the
    overlap region counted twice, which is the bug ``_window_lines`` fixes. The
    share is 76.3% either way, so the load-bearing claim (about three quarters
    carry no id) does not rest on which instrument you use. The caller's fallback
    is positional for that reason — see ``_window_lines``.
    """
    for value in (
        record.get("uuid"),
        record.get("id"),
        records.as_dict(record.get("payload")).get("id"),
    ):
        if isinstance(value, str) and value:
            return value
    return ""


def _window_lines(config: RuntimeConfig, path: str) -> list[str]:
    """The head window's lines then the tail window's, with no line in both.

    Cut apart on byte offsets rather than deduped afterwards, because the two
    windows overlap on any file under ``observer_head_bytes + tail_bytes`` —
    completely, on any file the tail read swallows whole. The old concatenation
    leaned on the dedup key to collapse that overlap, and the key falls back to
    the message TEXT on the 76.4% of Codex user records carrying no
    ``payload.id``: a prompt repeated verbatim later in the session was then
    dropped as a duplicate of its own first occurrence, and the goal stayed on
    whatever came between them. Disjoint windows make that fallback positional,
    so the only thing the key still has to collapse is a genuine replay — a
    resumed transcript rewriting earlier records, which carry their original ids.
    """
    tail_lines = runtime_io.read_tail(config, path)
    try:
        size = os.path.getsize(path)
    except OSError:
        return tail_lines
    if size <= config.tail_bytes:
        # The tail read took the whole file, so the head window is a prefix of
        # what is already here.
        return tail_lines
    try:
        head = runtime_io.read_prefix_bytes(
            path, max_bytes=config.observer_head_bytes, harness=True
        )
    except OSError:
        return tail_lines
    # The first byte the tail read covers. A head line starting at or after it is
    # in `tail_lines` already; one starting before it cannot be, because the tail
    # read drops its own partial first line.
    floor = size - config.tail_bytes
    head_lines: list[str] = []
    offset = 0
    for raw in head.split(b"\n"):
        if offset >= floor:
            break
        head_lines.append(raw.decode("utf-8", "replace"))
        offset += len(raw) + 1
    return head_lines + tail_lines
