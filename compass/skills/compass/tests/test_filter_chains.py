"""Callers that filter one text more than once. Values are made here and a failure never prints one."""

from __future__ import annotations

import ast
import itertools
import json
import random
import string
import tempfile
import textwrap
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Final

from compass_runtime import (
    annotation_prompts,
    codex_goal_sources,
    codex_holds,
    correction,
    goal_find,
    message_events,
    message_records,
    observer,
    project_gates,
    prompt_words,
    reading_ledger,
    reading_maps,
    reading_prompt,
    reading_verdict,
    record_text,
    semantic_history,
    session_goals,
    session_source,
    session_summary,
    sessions,
    shell_calls,
    transcript_words,
    transcripts,
    value_scrub,
)
from compass_runtime.plan import grammar, markdown, model, publish, tracker_linear
from compass_runtime.redaction import rows
from compass_runtime.redaction.patterns import SECRET_MARKER

from .support import make_runtime
from .test_header_redaction import made

if TYPE_CHECKING:
    from collections.abc import Iterator

LETTERS: Final = "abcdefghjkmnpqrstuvwxyz"
RUNTIME: Final = Path(__file__).resolve().parents[1] / "compass_runtime"

# The filters a text can go through, by name: the published readings, the older readings they are
# built from, the echo and link filters, tag and control removal, and the readers that wrap one.
FILTERS: Final = frozenset(
    [
        "redact_secrets",
        "redact_clip",
        "safe_text",
        "redact_title",
        "redact_output",
        "redact_project_label",
        "redact_label_secrets",
        "mask_prose",
        "mask_words",
        "_base_secrets",
        "_base_clip",
        "_base_text",
        "_base_label",
        "_base_prose",
        "_base_words",
        "settled",
        "cover",
        "cover_words",
        "cover_tail",
        "cover_older",
        "cover_rest",
        "cover_label",
        "scrub",
        "scrub_values",
        "finished",
        "_base_scrub",
        "late_scrub",
        "hosts_only",
        "_hosts",
        "_PROMPT_TAG_RE",
        "_ISSUE_CONTROLS",
        "_strip_controls",
        "_strip_openers",
        "_visible",
        "prompt_title",
        "bounded_title",
        "command_direction",
        "redact_command_framing",
        "_command_argument",
        "_base_title",
        "_base_direction",
        "_masked_window_words",
        "whole_message_words",
        "instruction_line",
        "direction_review",
        "_base_review",
        "neutralised",
        "_field_text",
        "_base_field",
        "_semantic_line",
        "_scrubbed_tail",
        "_base_clean",
        "_base_line",
        "_base_issue_words",
        "unfinished_words",
        "_unfinished_goal_words",
        "redact_label_end",
        "safe_lines",
        "sent_tail",
    ]
)
# An answer without header masks. Whoever takes one has to cover it, or hand it on.
UNFINISHED: Final = ("_base_", "unfinished_", "_unfinished_")


Names = dict[str, str]


def _module_names(tree: ast.Module) -> Names:
    """What a bare name can mean in this module: its own definitions, and imports by any alias."""
    names: Names = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names[node.name] = node.name
        elif isinstance(node, ast.Assign):
            names.update((t.id, t.id) for t in node.targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.ImportFrom):
            names.update((alias.asname or alias.name, alias.name) for alias in node.names)
    return names


def _used(node: ast.AST, names: Names) -> str:
    name = ""
    if isinstance(node, ast.Attribute):
        # `finished` is a common method name. Only the module's own counts.
        owner = node.value.id if isinstance(node.value, ast.Name) else ""
        name = node.attr if node.attr != "finished" or owner == "value_scrub" else ""
    elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
        name = names.get(node.id, "")
    return name if name in FILTERS else ""


def _function_uses(function: ast.AST, names: Names) -> tuple[str, ...]:
    nodes = list(ast.walk(function))
    # A name the function assigns is its own, or another name for a filter.
    local = {n.id: "" for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    for node in nodes:
        if isinstance(node, ast.Assign) and (name := _used(node.value, names)):
            local.update((t.id, name) for t in node.targets if isinstance(t, ast.Name))
    return tuple(sorted(filter(None, (_used(node, names | local) for node in nodes))))


def filter_uses(source: str) -> dict[str, tuple[str, ...]]:
    """Each outermost function of a module that names two filters or more, or one whose answer has
    no header masks yet, and which. A name counts where it is read, called or not."""
    tree = ast.parse(source)
    names = _module_names(tree)
    found = {}

    def visit(node: ast.AST, owner: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                uses = _function_uses(child, names)
                if len(uses) > 1 or any(use.startswith(UNFINISHED) for use in uses):
                    found[owner + child.name] = uses
            else:
                visit(child, f"{owner}{child.name}." if isinstance(child, ast.ClassDef) else owner)

    visit(tree, "")
    return found


FIELDS: Final = "Separate fields, each filtered once."
EITHER: Final = "Alternatives. One of them filters a given text."
ASKS: Final = "Asks a question about the words and publishes none of them."
COVERED: Final = "Older readings, then one cover of its own answer."
# module:function -> (every filter it uses, why that is safe). A chain of filters runs the older
# readings, and only the finished answer is covered. A new function here needs that review, and so
# does a new filter in a reviewed one: docs/design-redaction.md#header-masks-go-on-last.
REVIEWED: Final = {
    "annotation_prompts.py:direction_review": ("_base_review cover", COVERED),
    "annotation_prompts.py:_base_review": (
        "_base_prose*2 _base_text*3",
        "Older readings only. `direction_review` and `prompt_choice` cover.",
    ),
    "annotation_prompts.py:prompt_choice": ("_base_review _base_text cover", COVERED),
    "annotation_records.py:_line": ("safe_text*2", FIELDS),
    "annotation_records.py:_criterion": ("safe_text*3", FIELDS),
    "annotation_records.py:_goal_verdict": ("safe_text*2", FIELDS),
    "annotation_records.py:_assessment": ("safe_text*2", FIELDS),
    "annotation_records.py:_typed_lines": (
        "safe_text*2",
        "Same text twice, to tell whether the bound cut it.",
    ),
    "board_rows.py:_redact_in_place": ("redact_label_secrets redact_secrets", EITHER),
    "check_results.py:_scrubbed_tail": (
        "cover_tail late_scrub*2 redact_output scrub*3 sent_tail",
        "`cover_tail` finishes the older tail and reads it as a prompt does. Added lists stand alone.",
    ),
    "claude_data.py:input_summary": ("safe_text*2", EITHER),
    "claude_data.py:session_title": ("prompt_title safe_text", EITHER),
    "codex_goal_sources.py:_Audit.visit": (
        "_base_prose _base_text",
        "For the goal menu, whose `prompt_choice` covers.",
    ),
    "codex_transcripts.py:_codex_mirror_source": (
        "_base_prose _base_text",
        "Compared with the goal menu's own words, and published nowhere.",
    ),
    "codex_transcripts.py:codex_instruction": ("bounded_title safe_text", FIELDS),
    "collectors/antigravity.py:collect": ("redact_clip*2", FIELDS),
    "collectors/claude.py:published_agent": ("redact_clip*2", FIELDS),
    "collectors/claude.py:collect": ("redact_clip*2", FIELDS),
    "collectors/cursor.py:_meta_fields": ("redact_clip safe_text*2", FIELDS),
    "collectors/droid.py:collect": ("redact_clip*2", FIELDS),
    "collectors/goose.py:_collect_db": ("redact_clip*2", FIELDS),
    "collectors/opencode.py:_v2_history": ("safe_text*2", FIELDS),
    "collectors/opencode.py:collect_databases": ("redact_clip*2 safe_text", FIELDS),
    "copied_corrections.py:_key": ("safe_text*2", FIELDS),
    "copied_corrections.py:_scan": (
        "_base_title bounded_title instruction_line",
        "One message as two rows hold it. Each row's own reader covers it once.",
    ),
    "correction.py:neutralised": (
        "_base_secrets _base_text*2 _strip_openers _visible cover",
        COVERED,
    ),
    "correction.py:_quote": ("neutralised*2", FIELDS),
    "correction.py:_redact_joined": ("_base_secrets", "Older readings only. `neutralised` covers."),
    "deliveries.py:_entry": ("safe_text*3", FIELDS),
    "departures.py:_entry": ("safe_text*7", FIELDS),
    "dismissals.py:_entry": ("safe_text*2", FIELDS),
    "dismissals.py:_key": ("safe_text*2", FIELDS),
    "ends.py:_entry": ("safe_text*2", FIELDS),
    "harness_prompts.py:instruction_line": ("_base_text cover", COVERED),
    "history.py:_text": (
        "_base_text cover cover_label settled",
        "A row settles as a label or as a text, so its own answer reads back unchanged.",
    ),
    "history.py:_base_text": ("_base_label _base_text", EITHER),
    "http_asks.py:AskRoutes._ask": ("safe_text*2", FIELDS),
    "link_hosts.py:_validated_link_host": ("_base_secrets", ASKS),
    "live_monitor.py:build_prompt": (
        "redact_secrets safe_text",
        "The goal and each turn are separate fields. A turn is a stored row read again.",
    ),
    "message_events.py:whole_message_words": ("cover unfinished_words", COVERED),
    "message_events.py:_agent_message_event": (
        "_base_prose _base_text _semantic_line cover",
        COVERED,
    ),
    "message_events.py:_direction_event": (
        "_semantic_line*2",
        "Same text twice, to tell whether the bound cut it.",
    ),
    "message_events.py:_masked_window_words": (
        "_base_direction*2 _base_prose*2",
        "Older readings only. Every caller covers its own answer.",
    ),
    "message_events.py:unfinished_words": (
        "_base_text _masked_window_words",
        "`whole_message_words`, the summary and the wider message cover their own answers.",
    ),
    "notifications.py:notify_mac": ("safe_text*2", FIELDS),
    "observer.py:CodexGoalModel._summarize": (
        "redact_secrets safe_text",
        "The stage and the excerpt are separate fields.",
    ),
    "observer.py:_derive_goal_deterministic": (
        "_base_direction _base_text _base_title cover",
        COVERED,
    ),
    "observer.py:_model_context": ("_base_direction _base_text _base_title cover", COVERED),
    "plan/grammar.py:lane_mentions": ("_base_secrets*2 cover", COVERED),
    "plan/markdown.py:description_done_when": ("_base_secrets*2 cover hosts_only", COVERED),
    "plan/markdown.py:_issue_words": ("_base_issue_words cover", COVERED),
    "plan/markdown.py:_base_issue_words": (
        "_ISSUE_CONTROLS _base_secrets*2 hosts_only*3",
        "Older readings only. `_issue_words` covers.",
    ),
    "plan/publish.py:_hosts": (
        "_base_secrets hosts_only",
        "Older readings only. `_text` and `_diagram` cover.",
    ),
    "plan/publish.py:_text": ("_hosts*3 _strip_controls*2 cover", COVERED),
    "plan/publish.py:_diagram": (
        "_hosts*2 cover*3",
        "Older readings, then one cover for each label and line.",
    ),
    "plan/tracker_linear.py:_title": ("_base_secrets cover hosts_only", COVERED),
    "project_context.py:masked_focus": (
        "cover_label*3",
        "Each part of a selector, then the two joined.",
    ),
    "project_context.py:_base_focus": (
        "_base_label*5",
        "Older readings only. `masked_focus` covers.",
    ),
    "project_context.py:_active_child_assignments": ("safe_text*3", FIELDS),
    "project_context.py:collect": ("redact_project_label*2", FIELDS),
    "project_gates.py:_gate_event": (
        "_base_text*2 cover safe_text*3",
        "Fields once each. The reason is read twice before its one cover.",
    ),
    "prompt_words.py:_command_argument": (
        "_PROMPT_TAG_RE*2 _base_prose*2 _base_secrets _base_text",
        "Older readings only. The title or direction covers.",
    ),
    "prompt_words.py:prompt_title": ("_base_title cover", COVERED),
    "prompt_words.py:bounded_title": ("_base_text _base_title cover", COVERED),
    "prompt_words.py:_plain_words": (
        "_base_secrets",
        "Older readings only, for `_base_title`, whose every caller covers.",
    ),
    "prompt_words.py:_base_title": (
        "_PROMPT_TAG_RE _base_secrets*2 _command_argument",
        "Older readings only. Every caller covers its own answer.",
    ),
    "prompt_words.py:redact_command_framing": (
        "_base_secrets*3",
        "Older readings of a record's fields. Every reader of the record covers.",
    ),
    "prompt_words.py:command_direction": ("_base_direction cover", COVERED),
    "prompt_words.py:_base_direction": (
        "_base_secrets _base_title _command_argument",
        "Older readings only. Every caller covers its own answer.",
    ),
    "prompt_words.py:instruction_from": ("_base_title*2 instruction_line*2", EITHER),
    "prompt_words.py:harness_control_prompt": ("_base_title", ASKS),
    "prompt_words.py:states_work": ("_base_title", ASKS),
    "reading.py:_goal_source_candidates": ("safe_text*2", FIELDS),
    "reading.py:adopted_prompt": ("safe_text*2", FIELDS),
    "reading_ledger.py:_field_text": ("_base_field cover", COVERED),
    "reading_ledger.py:_tool_report_summary": ("safe_text*2", EITHER),
    "reading_ledger.py:build_ledger": ("safe_text*5", FIELDS),
    "reading_ledger.py:_add_agent_words": ("_base_field _base_text cover", COVERED),
    "reading_ledger.py:_base_field": (
        "_base_text",
        "Older readings only. Each reader of a prompt field covers.",
    ),
    "reading_maps.py:_detail": ("_base_prose _base_scrub _base_text finished", COVERED),
    "reading_prompt.py:_header": ("redact_secrets*2", FIELDS),
    "reading_prompt.py:_wider_messages": ("_base_field _base_prose cover", COVERED),
    "reading_prompt.py:_newest_final": ("_base_field _base_text cover", COVERED),
    "reading_prompt.py:build_prompt": ("_field_text*2", FIELDS),
    "reading_verdict.py:_resolve_one": ("_base_scrub _base_text finished", COVERED),
    "reading_verdict.py:_with_small_words": (
        "_base_scrub _base_text",
        "Older readings only, for `_resolve_one`, which covers. The second is only compared.",
    ),
    "record_text.py:_message_title": ("_base_direction _base_text _semantic_line cover", COVERED),
    "record_text.py:_message_words": ("_base_direction _base_text cover", COVERED),
    "redaction/direction.py:_direction_paths": (
        "_base_text",
        "A step of the older direction reading.",
    ),
    "redaction/direction.py:_direction_logins": (
        "_base_text",
        "A step of the older direction reading.",
    ),
    "redaction/prose.py:mask_prose": ("_base_prose cover", COVERED),
    "redaction/header_masks.py:HeaderMasks.cover_tail": (
        "cover_older cover_rest",
        "The older masks finish on the tail alone, then join the rest for one cover.",
    ),
    "redaction/rows.py:redact_project_label": (
        "_base_label cover_label settled",
        "A label settles, so its own answer reads back unchanged.",
    ),
    "redaction/rows.py:redact_secrets": ("_base_secrets cover", COVERED),
    "redaction/rows.py:redact_tail": ("_base_secrets cover_tail", COVERED),
    "redaction/rows.py:sent_tail": ("_base_text*2 cover", COVERED),
    "redaction/rows.py:redact_label_secrets": ("_base_secrets cover_label", COVERED),
    "redaction/rows.py:redact_clip": ("_base_clip cover", COVERED),
    "redaction/rows.py:safe_text": ("_base_text cover", COVERED),
    "redaction/rows.py:safe_lines": (
        "_base_text cover cover_older cover_rest redact_secrets",
        "Each reading starts from the older lines or the text as written. Their masks are united.",
    ),
    "redaction/rows.py:_later_spans": ("_base_text", "A step of the older row reading."),
    "redaction/rows.py:redact_label_end": (
        "_base_label*2 redact_project_label*2",
        "The whole label's masks, then the older reading of the end, then one settling of it.",
    ),
    "redaction/rows.py:redact_title": ("_base_clip", "`shell_lexer._render_line` covers."),
    "redaction/rows.py:_base_clip": ("_base_secrets", "Older readings only. `redact_clip` covers."),
    "redaction/words.py:mask_words": ("_base_words cover_words", COVERED),
    "semantic_facts.py:_semantic_fact_from_event": ("safe_text*2", FIELDS),
    "semantic_graph.py:_semantic_observer_facts": ("safe_text*2", FIELDS),
    "semantic_graph.py:_focused_graph_scope": ("safe_text*2", FIELDS),
    "semantic_history.py:_source_identity": ("safe_text*5", EITHER),
    "semantic_history.py:_event_from_fact": ("safe_text*3", FIELDS),
    "semantic_history.py:_final_output_events": (
        "_base_text*3 cover*3 safe_text*3",
        "Older lines. The detail, summary and question each cover once.",
    ),
    "semantic_history.py:_assignment_events": ("safe_text*9", FIELDS),
    "semantic_history.py:_attach_relations": ("safe_text*6", FIELDS),
    "session_goals.py:_goal_words": ("_base_line cover", COVERED),
    "session_goals.py:_base_line": (
        "_base_prose _base_text",
        "Older readings only. `_goal_words` and `_verdict_reason` cover.",
    ),
    "session_goals.py:_verdict_reason": ("_base_line cover", COVERED),
    "session_source.py:_relayed": (
        "_base_prose _base_text",
        "For `session_summary._message_text`, which covers.",
    ),
    "session_source.py:_message": (
        "unfinished_words",
        "For `session_summary._message_text`, which covers.",
    ),
    "session_summary.py:_clean": ("_base_clean cover", COVERED),
    "session_summary.py:_base_clean": (
        "_base_secrets _base_text",
        "Older readings only. `_clean` and `_message_text` cover.",
    ),
    "session_summary.py:_message_text": ("_base_clean _base_prose cover", COVERED),
    "sessions.py:bounded_project_label": ("redact_label_end redact_project_label", EITHER),
    "sessions.py:apply_project_identity": ("redact_project_label*2", FIELDS),
    "shell_checks.py:_call_parts": (
        "_base_words",
        "For `shell_lexer._command_line`, which covers.",
    ),
    "shell_lexer.py:_title_words": ("_base_words*2", "Older readings only. `_render_line` covers."),
    "shell_lexer.py:_render_line": ("_base_text cover redact_title", COVERED),
    "shell_lexer.py:_readable_word": ("_base_words", ASKS),
    "transcript_words.py:transcript_window_words": (
        "_base_text _masked_window_words cover",
        COVERED,
    ),
    "transcript_words.py:_agent_whole_words": ("_base_prose _base_text cover", COVERED),
    "transcript_words.py:_complete_request_digest": ("_base_prose _base_text cover", COVERED),
    "transcript_words.py:transcript_message_words": (
        "unfinished_words",
        "For `reading_prompt._wider_messages`, which covers.",
    ),
    "transcript_words.py:_read_first_prompt_words": (
        "_base_direction _unfinished_goal_words",
        "For the goal menu, whose `prompt_choice` covers.",
    ),
    "transcript_words.py:_unfinished_goal_words": (
        "_base_prose _base_text*2",
        "For the goal menu, whose `prompt_choice` covers.",
    ),
    "transcript_words.py:_transcript_user_scan": (
        "_unfinished_goal_words",
        "For the goal menu, whose `prompt_choice` covers.",
    ),
    "transcript_words.py:_direction_words": (
        "_base_direction",
        "For `direction_review` and `prompt_choice`, which cover.",
    ),
    "transcripts.py:_preview_cut": ("_PROMPT_TAG_RE _base_secrets cover prompt_title", COVERED),
    "transcripts.py:_scan_first_prompt": ("bounded_title safe_text", FIELDS),
    "value_scrub.py:scrub": (
        "_base_scrub*2 late_scrub",
        "The older values, then the added ones, for an answer nothing filters again.",
    ),
    "value_scrub.py:late_scrub": (
        "_base_scrub*3",
        "Each pass reads the same text, and what any of them hides stays hidden.",
    ),
    "value_scrub.py:finished": (
        "_base_scrub*2 cover late_scrub",
        "The last step of a caller's answer: each added list on its own, then one cover.",
    ),
    "work_evidence.py:_task_assignment": ("_semantic_line*2", EITHER),
    "work_evidence.py:_result_text": ("safe_text*2", EITHER),
}


def unreviewed(module: str, source: str) -> list[str]:
    """Functions of `module` that filter a text more than once and were not reviewed as they are."""
    return [
        f"{module}:{owner} uses {uses}"
        for owner, names in filter_uses(source).items()
        if (uses := listed(names)) != REVIEWED.get(f"{module}:{owner}", ("",))[0]
    ]


def listed(names: tuple[str, ...]) -> str:
    return " ".join(f"{name}*{n}" if n > 1 else name for name, n in Counter(names).items())


CONFIG: Any = SimpleNamespace(
    home="/Users/nobody",
    prompt_path_collapse_min_length=24,
    os_name="posix",
    observer_goal_cap_chars=400,
    observer_model_context_chars=6000,
    observer_block_cap_chars=4096,
)
COMMAND = (
    "<command-message>ship</command-message>\n<command-name>/ship</command-name>\n"
    "<command-args>{}</command-args>"
)


# A record's words are masked as they are read, and these readers get them later on one line. A
# header's name the older masks took by then, or its line, is gone, and `main` shows the value too.
RECORDED: Final = frozenset(["agent message", "whole reply", "relayed message", "Codex choice"])
ONE_LINE: Final = RECORDED - {"agent message", "whole reply"} | {
    "wider message",
    "summary message",
    "goal choice",
    "goal finder",
    "first prompt",
    "prompt title",
}


def swallowed() -> str:
    """A header's name that the older mask of the value before it takes along."""
    return f"Authorization={made(20)}+--X-N8N-API-KEY"


def seen(shown: str | None, value: str) -> bool:
    return any(value[i : i + 5] in (shown or "") for i in range(len(value) - 4))


def held(command: str) -> value_scrub.MaskedValues:
    values = shell_calls._ShellCall(0.0, "", {"command": command}).masked_values
    return value_scrub.MaskedValues(values, values.added, values.late)


def record(text: str) -> dict[str, Any]:
    return {
        "type": "user",
        "uuid": "u1",
        "timestamp": "2026-10-01T00:00:00Z",
        "message": {"role": "user", "content": text},
    }


def read_again(row: dict[str, Any]) -> Iterator[tuple[str, str | None]]:
    """The words a reading, a summary and the goal menu take from a transcript and mask again."""
    with tempfile.TemporaryDirectory() as directory:
        config, state = make_runtime(state_home=directory, state_dir=Path(directory))
        path = str(Path(directory) / "s1.jsonl")
        raw = json.dumps(row).encode()
        Path(path).write_bytes(raw + b"\n")
        source = config, state, path, "claude", "s1"
        listed = reading_ledger.build_ledger(
            transcript_words.transcript_user_facts(*source), "claude", "s1"
        )
        stamp = transcript_words.transcript_stamp(path)
        ledgered = transcript_words.transcript_window_words(config, path, "claude", "s1", listed)
        yield "window words", ledgered[0]["reader_words"] if ledgered else None
        whole = transcript_words.transcript_message_words(
            config, path, "claude", "s1", listed, max_bytes=9000, expected_stamp=stamp
        )
        wider: Any = reading_prompt._wider_messages(listed, lambda *_: whole, 4096)
        yield "wider message", next((entry["words"] for entry in wider.values()), None)
        entry = session_source._message(config, raw, row, "claude", "s1")
        yield "summary message", session_summary._message_text(entry)[1] if entry else None
        facts = transcript_words.transcript_user_facts(*source, goal_choices=True)
        choices = annotation_prompts.prompt_choices({"harness": "claude", "sid": "s1"}, facts, 4096)
        yield "goal choice", choices[0]["text"] if choices else None
        prompts = goal_find.prompts_from_facts(facts, ordinal=lambda _: 1)
        yield "goal finder", prompts[0].text if prompts else None
        first = transcript_words.first_prompt_words(*source)
        choice = first and annotation_prompts.prompt_choice("f", 1.0, first[1], 4096)
        yield "first prompt", choice["text"] if choice else None


def prompt_readers(text: str) -> Iterator[tuple[str, str | None]]:
    """A slash command as each reader of a transcript publishes it."""
    yield "title", prompt_words.prompt_title(CONFIG, text, 400)
    yield "direction", prompt_words.command_direction(CONFIG, text)
    message = message_records.parse_reader_record(record(text), cap=9000)
    assert message is not None
    words = message["text"]
    yield "record title", record_text._message_title(CONFIG, words, "claude")
    yield "record words", record_text._message_words(CONFIG, words, "claude")
    yield "whole words", message_events.whole_message_words(CONFIG, record(text), "claude", 4096)
    messages = [{"role": "user", "text": words}]
    yield "goal model", observer._model_context(CONFIG, messages)
    yield "derived goal", observer._derive_goal_deterministic(CONFIG, messages)[0]
    line = prompt_words.instruction_from(CONFIG, (text, 1.0), None, None)
    yield "instruction", line["text"] if line else None
    yield from read_again(record(text))


def codex_choice(text: str) -> str | None:
    """A Codex message whose words the goal audit has to read again."""
    config, _ = make_runtime()
    content = [{"type": "input_text", "text": text}]
    row = {
        "timestamp": "2026-10-01T00:00:00Z",
        "type": "response_item",
        "payload": {"type": "message", "role": "user", "content": content},
    }
    fact = transcript_words._ordinary_word_fact(config, row, "codex", "s")
    assert fact is not None
    audit = codex_goal_sources._Audit(config, "s", {fact["at"]}, None)
    reference = codex_holds.fact_reference(fact, "s")
    assert reference is not None
    audit.needs_words = {codex_goal_sources._key(reference)}
    audit.visit(json.dumps(row).encode())
    (words,) = audit.words.values()
    choice = annotation_prompts.prompt_choice("f", 1.0, words, 4096)
    return choice["text"] if choice else None


def final_outputs(text: str) -> list[tuple[str, str, str | None]]:
    row = {"harness": "claude", "sid": "s", "last_activity": 5.0, "last_output": text}
    facts = [event["fact"] for event in semantic_history._final_output_events([row])]
    return [
        (f["detail"], f["summary"], f.get("authorization_request", {}).get("question"))
        for f in facts
    ]


def text_readers(text: str) -> Iterator[tuple[str, str | None]]:
    """Text a person, an agent or a harness wrote, as each caller that filters it twice answers."""
    reply = record(text) | {"type": "assistant", "message": {"role": "assistant", "content": text}}
    event = message_events._agent_message_event(CONFIG, reply, "claude", "s")
    yield "agent message", event["agent_words"] if event else None
    yield "whole reply", transcript_words._agent_whole_words(reply, 9000)
    relayed = record(f"Another Claude session sent a message:\n{text}")
    entry = session_source._relayed(b" " * 9000, relayed, "claude", "s")
    yield "relayed message", session_summary._message_text(entry)[1] if entry else None
    yield "Codex choice", codex_choice(text)
    yield "goal", session_goals._goal_words(text)
    yield "goal verdict", session_goals._verdict_reason(text)
    yield "summary field", session_summary._clean(text)
    message: Any = SimpleNamespace(words=text, kind="agent")
    yield "summary message", session_summary._message_text(message)[1]
    yield "correction", correction.neutralised(text, 4096)
    yield "direction review", annotation_prompts.direction_review(text, 4096)[0]
    choice = annotation_prompts.prompt_choice("f", 1.0, text, 4096)
    yield "prompt choice", choice and choice["text"]
    yield "prompt title", prompt_words.bounded_title(CONFIG, " ".join(text.split()), 400)
    yield "reading field", reading_ledger._field_text(text, 4096)
    yield "output tail", reading_ledger._tail_field(text)
    row: Any = {"id": "f", "at": 1.0, "type": "agent_message", "author": "agent"}
    row |= {"source": "transcript", "summary": "Said something"}
    said = row.copy()
    reading_ledger._add_agent_words(said, {"type": "agent_message", "agent_words": text})
    yield "agent words", said["agent_words"]
    answer = {"outcome": "whole", "fact_id": "f", "at": 1.0, "words": text}
    final: Any = reading_prompt._newest_final([row], lambda _: answer, share=4096)[1]
    yield "final reply", (final or {}).get("agent_words")
    whole = [{"id": "f", "at": 1.0, "words": text, "total": len(text)}]
    wider: Any = reading_prompt._wider_messages([row], lambda *_: whole, 4096)
    yield "wider message", next(iter(wider.values())).get("agent_words")
    yield "reading detail", reading_maps._detail(text, (), scrub_partial=False)[0]
    verdict = reading_verdict._resolve_one(
        {"token": "departure", "cites": (1,), "detail": text},
        {1: row},
        name="goal",
        clause="Ship it",
        detail_cap_chars=4096,
    )
    yield "reading explanation", verdict["detail"]
    ((detail, summary, _),) = final_outputs(text)
    yield "final output", detail
    yield "final summary", summary
    gate = {"at": "2026-10-01T00:00:00Z", "decision": "go", "reason": text}
    row = project_gates._gate_event(CONFIG, gate, "s", "e", "t", "w", "b", "claude", "s")
    yield "gate reason", row and row["detail"]
    origin = model.Origin(model.Source("file", "a", "a.md"))
    yield "diagram", publish._diagram(model.Diagram("text", "c", text, origin))["body"]
    yield "caption", publish._diagram(model.Diagram("text", text, "c", origin))["caption"]


def board_readers(text: str) -> Iterator[tuple[str, str | None]]:
    yield "issue", markdown._issue_words(text)
    yield "board text", publish._text(text)
    yield "issue on the board", publish._text(markdown._issue_words(text))
    yield "tracker title", tracker_linear._title(text)
    yield "done when", markdown.description_done_when(f"Done when: {text}")


class FilteredTwiceTest(unittest.TestCase):
    def private(self, answers: Iterator[tuple[str, str | None]], *values: str, **case: str) -> None:
        for surface, shown in answers:
            with self.subTest(surface=surface, **case):
                self.assertFalse(any(seen(shown, value) for value in values))

    def test_a_reader_never_sees_a_password_the_agent_repeats_after_a_header_name(self) -> None:
        for form, name in itertools.product(
            ("It sent {}: {} and passed", "It sent {}:\n  {}"),
            ("X-Auth-Key", "Authorization", "X-Api-Key"),
        ):
            password = f"{made(16)},{made(16)}"
            values = held(f"app --password '{password}'")
            shown = reading_maps._detail(form.format(name, password), values, scrub_partial=False)
            with self.subTest(form=form, name=name):
                self.assertTrue(shown[0])
                self.assertFalse(any(seen(shown[0], part) for part in password.split(",")))

    def test_a_reader_never_sees_a_password_with_a_header_inside_it(self) -> None:
        for join in ("+", " --", "&"):
            first, last = made(16), made(24)
            password = f"{first}{join}X-Auth-Key:{last}"
            values = held(f"app --password '{password}'")
            shown = reading_maps._detail(
                f"The reply was {password} in output", values, scrub_partial=False
            )
            with self.subTest(join=join):
                self.assertTrue(shown[0])
                self.assertFalse(seen(shown[0], first) or seen(shown[0], last))

    def test_a_reader_never_sees_a_header_value_the_agent_repeats_from_a_command(self) -> None:
        # The reply names no header. Only the command's own words say what the value is.
        for command, reply in itertools.product(
            ("echo 'X-Auth-Key: {}'", "send Fastly-Key: {}"),
            ("The reply was {} in output", "<b>{}</b> came back"),
        ):
            key = made(14)
            values, text = held(command.format(key)), reply.format(key)
            said: Any = {"id": "f", "at": 1.0, "type": "agent_message", "author": "agent"}
            said |= {"source": "transcript", "summary": "Said something"}
            verdict = reading_verdict._resolve_one(
                {"token": "departure", "cites": (1,), "detail": text},
                {1: said},
                name="goal",
                clause="Ship it",
                detail_cap_chars=4096,
                masked_values=values,
            )
            detail = reading_maps._detail(text, values, scrub_partial=False)[0]
            answers = (("detail", detail), ("explanation", verdict["detail"]))
            self.private(iter(answers), key, command=command, reply=reply)
            self.assertTrue(detail and verdict["detail"])

    def test_a_reading_is_withheld_when_a_commands_header_values_cannot_be_searched_for(
        self,
    ) -> None:
        # Every stand-in the search needs is already in the reply.
        reply = f"it echoed {''.join(value_scrub._SCRUB_STAND_INS)}"
        values = held(f"echo 'X-Auth-Key: {made(14)}'")
        answer = value_scrub.finished(reply, reply, values)
        self.assertEqual((SECRET_MARKER, False), (answer.text, answer.complete))

    def test_a_reader_never_sees_a_password_a_command_holds_after_a_tagged_header(self) -> None:
        for name, tag, after in itertools.product(
            ("X-Auth-Key", "-X-Api-Key"),
            ("code", "b"),
            ("mysql -h db -p{}", "sshpass -p {} ssh me@host"),
        ):
            key, password = made(24), made(20)
            text = f"check {name}: <{tag}>{key}</{tag}> then {after.format(password)}"
            self.private(
                prompt_readers(COMMAND.format(text)), key, password, name=name, tag=tag, after=after
            )

    def test_a_reader_never_sees_a_header_value_in_an_answer_filtered_twice(self) -> None:
        """Each caller's own cover: a mask can only go on last if every one of them puts it on."""
        for form in (
            "Check X-Auth-Key: {} then go",
            "Check -X-Api-Key: {} then go",
            "Check it: X-Auth-Key:\n  {}\nthen go",
        ):
            key = made(24)
            text = form.format(key)
            self.private(text_readers(text), key, form=form)
            self.private(board_readers(text), key, form=form)
            self.private(prompt_readers(COMMAND.format(text)), key, form=form)
            answers = [*text_readers(text), *board_readers(text)]
            self.assertTrue(all("Check" in (shown or "") for _, shown in answers))

    def test_a_reader_never_sees_a_key_whose_header_name_an_older_mask_took(self) -> None:
        # Only the caller's raw input still names the header, never its answer.
        key = made(24)
        text = f"Check Authorization: Bearer X-Auth-Key: {key} then go"
        self.private(((s, a) for s, a in text_readers(text) if s not in RECORDED), key)
        self.private(board_readers(text), key)

    def test_a_reader_never_sees_a_key_alone_on_the_last_line_of_a_command(self) -> None:
        # The command's closing tag follows the key, and is no part of its line.
        for name in ("X-Api-Key", "X-Auth-Key"):
            key = "Report" + made(4) + "1"
            text = COMMAND.format(f"{name}:\r\n  {key}")
            self.private(prompt_readers(text), key, name=name)

    def test_a_reader_never_sees_a_cookie_below_its_name_in_a_command(self) -> None:
        for form in ("Cookie:\n id={}", "Set-Cookie:\r\n\tsid={}", "-Cookie:\n a=1; id={}"):
            key = made(24)
            text = COMMAND.format(form.format(key))
            shown = prompt_words.prompt_title(CONFIG, text, 400)
            self.private(prompt_readers(text), key, form=form)
            self.assertIn("ookie:", shown or "")
            self.assertIn("id=", shown or "")
        # A setting further on that only looks like one stays.
        text = COMMAND.format("Cookie:\n id=staging7\nthen use mode=staging7")
        self.assertIn("mode=staging7", prompt_words.prompt_title(CONFIG, text, 400) or "")

    def test_a_reader_never_sees_a_value_past_a_tagged_authorization_below_its_name(self) -> None:
        for name in ("Authorization", "Api-Key"):
            key, password = made(24), made(20)
            text = COMMAND.format(f"{name}:\n <b>{key}</b> :{password}")
            answers = ((s, a) for s, a in prompt_readers(text) if s in ("title", "direction"))
            self.private(answers, password, name=name)

    def test_a_reader_never_sees_the_end_of_a_link_a_header_name_stands_before(self) -> None:
        for name, link in itertools.product(
            ("X-Functions-Key", "X-Auth-Key", "-X-Api-Key"),
            (
                "https://hooks.example.org/services/{},{}",
                "https://hooks.example.org/{};{}",
                "hooks.example.org/{},{}",
                "<https://hooks.example.org/{},{}>",
                "https://hooks.example.org/{}/{}",
            ),
        ):
            first, last = made(20), made(20)
            text = f"Call it with {name}: {link.format(first, last)}"
            self.private(board_readers(text), first, last, name=name, link=link)

    def test_a_reader_never_sees_the_end_of_a_link_below_an_older_header(self) -> None:
        first, last = made(20), made(20)
        text = f"Call it with X-Api-Key:\n  https://hooks.example.org/{first},{last}"
        self.private(iter([("board text", publish._text(text))]), first, last)

    def test_a_reader_still_sees_the_host_of_a_link_named_like_a_service_header(self) -> None:
        # The port after the name is no header value. A mask on it would leave the link no host.
        for name in ("fastly-key", "x-auth-key"):
            shown = publish._text(f"See https://{name}:8443/docs then go")
            self.assertEqual(f"See {name} then go", shown)

    def test_a_reader_never_sees_a_key_the_next_line_continues(self) -> None:
        # On one line the words after the value read as prose, so only the raw lines show them.
        for name in ("X-Auth-Key", "-X-Api-Key"):
            key = "".join(random.choices(LETTERS, k=14))
            text = f"Check {name}: Bearer\n  {key}\nthen go"
            answers = (*prompt_readers(COMMAND.format(text)), *prompt_readers(text))
            answers += (*text_readers(text), *board_readers(text))
            self.private(((s, a) for s, a in answers if s not in ONE_LINE), key, name=name)

    def test_a_reader_never_sees_a_key_a_second_filter_would_have_hidden(self) -> None:
        """Words two functions mask in turn. The first leaves the header masks to the second."""
        for name in ("X-Master-Key", "X-Auth-Key"):
            first, last = made(24), made(9)
            text = f'Authorization: [redacted]{made(20)}(--X-Goog-Api-Key:"{first}, -{name}:"{last}'
            answers = (*prompt_readers(COMMAND.format(text)), *prompt_readers(text))
            chained = [(s, a) for s, a in answers if s in ONE_LINE]
            self.assertTrue(all(shown for _, shown in chained))
            self.private(iter(chained), first, name=name)
        for name in ("X-Auth-Key", "X-Master-Key"):
            first, last = ("".join(random.choices(LETTERS, k=size)) for size in (20, 14))
            text = f"-X-Functions-Key: Basic {first}({name}:\n  {last}"
            answers = (*prompt_readers(text), *text_readers(text))
            # The summary and the wider message show it on `main` too.
            menu = ONE_LINE - {"summary message", "wider message"}
            self.private(((s, a) for s, a in answers if s in menu), last, name=name)

    def test_a_reader_never_sees_a_password_at_the_end_of_a_project_name(self) -> None:
        for name in ("Fastly-Key", "X-Functions-Key"):
            password = made(14)
            folder = f'-repos-app; --{name}:"{made(24)}<!-- x -->mysql -p{password}'
            label = sessions.bounded_project_label(CONFIG, folder)
            self.private(iter([("project", label)]), password, name=name)
            self.assertEqual(label, rows.redact_project_label(label))

    def test_a_reader_never_sees_a_header_value_cut_from_its_name_in_a_project_name(self) -> None:
        for name in ("X-Auth-Key", "Fastly-Key"):
            first, middle, last = (made(24, string.digits * 4) for _ in range(3))
            for folder in (
                f"-repos-app-{name}:{first}-{middle}-{last}",
                f'-repos-app-{name}%3A%20{last}\n  -Authorization:"{middle}',
            ):
                label = sessions.bounded_project_label(CONFIG, folder)
                self.private(iter([("project", label)]), middle, last, name=name)

    def test_a_reader_never_sees_a_header_value_the_end_of_a_project_name_uncovers(self) -> None:
        # The first header's value takes the second name in the whole folder, and not in its end.
        words, key = "".join(random.choices(LETTERS, k=20)), made(32, string.digits * 4)
        folder = (
            f"-repos-cmd X-Master-Key:\r\n {words}[redacted]Fastly-Key:\n{key}&#44;password={key}"
        )
        label = sessions.bounded_project_label(CONFIG, folder)
        self.private(iter([("project", label)]), key)
        self.assertEqual(label, rows.redact_project_label(label))

    def test_a_reader_still_sees_a_whole_project_name_that_starts_like_a_cut_comment(self) -> None:
        # Only the end of a longer name can start inside a comment.
        for folder in (">build2025a", "!>release2025a notes"):
            self.assertEqual(folder, sessions.bounded_project_label(CONFIG, f"-{folder}"))

    def test_an_issue_with_a_key_below_its_first_line_gives_no_done_when(self) -> None:
        for name in ("X-Api-Key", "X-Goog-Api-Key"):
            text = f"Done when: it ships\n{name}:\n{made(24)}"
            self.assertIsNone(markdown.description_done_when(text))
        self.assertEqual("it ships", markdown.description_done_when("Done when: it ships\nLater"))

    def test_a_reader_never_sees_a_key_in_the_question_that_asks_to_push(self) -> None:
        for form in (
            "Approve push with X-Auth-Key: {} for this PR?",
            "Authorize push -X-Api-Key: {} PR?",
            f"Approve push {swallowed()}: {{}} PR?",
        ):
            key = made(24)
            text = f"Explicit authorization is required to push the PR.\n{form.format(key)}"
            ((_, _, question),) = final_outputs(text)
            self.assertIn("PR?", question or "")
            self.assertFalse(seen(question, key))

    def test_a_reader_never_sees_a_lane_named_by_a_header_value(self) -> None:
        names = "X-Auth-Key", "-X-Api-Key", swallowed()
        for name, fold in itertools.product(names, (False, True)):
            key = made(32, string.digits * 4)
            lanes = grammar.lane_mentions(f"lane-one {name}: {key}", fold=fold)
            self.assertIn("lane-one", lanes)
            self.assertFalse(seen(" ".join(lanes), key.casefold() if fold else key))

    def test_a_request_with_a_key_is_proved_by_words_that_hold_none(self) -> None:
        for name in ("X-Auth-Key", swallowed()):
            asked = [
                transcript_words.DirectionText(f"Check {name}: {made(24)} then go")
                for _ in range(3)
            ]
            proofs = set(map(transcript_words._complete_request_digest, asked))
            with self.subTest(name=name):
                self.assertEqual(1, len(proofs))

    def test_a_whole_first_prompt_with_a_key_is_not_called_cut(self) -> None:
        for name in ("X-Auth-Key", "-X-Api-Key", swallowed()):
            text = f"Check {name}: {made(24)} then go"
            preview = prompt_words.prompt_title(CONFIG, text, 400)
            self.assertFalse(transcripts._preview_cut(CONFIG, text, preview or ""))
            self.assertTrue(transcripts._preview_cut(CONFIG, f"{text}\nand more", preview or ""))


class ReviewedChainsTest(unittest.TestCase):
    """A review tripwire over names, not proof of what flows where. It follows an import or a local
    alias, and not a filter reached through a table, a loop or another function's answer."""

    CHAIN = """
        def _detail(raw, values):
            scrubbed = value_scrub.scrub(prose.mask_prose(raw), values, prose=True)
            return rows.safe_text(scrubbed.text, 4096)
        """

    def test_every_function_that_filters_twice_was_reviewed(self) -> None:
        found = set()
        for path in sorted(RUNTIME.rglob("*.py")):
            module = path.relative_to(RUNTIME).as_posix()
            source = path.read_text(encoding="utf-8")
            self.assertEqual([], unreviewed(module, source))
            found |= {f"{module}:{owner}" for owner in filter_uses(source)}
        self.assertEqual(set(), REVIEWED.keys() - found, "no longer filters twice")
        self.assertTrue(all(reason for _, reason in REVIEWED.values()))

    def test_a_new_function_that_scrubs_a_masked_answer_needs_review(self) -> None:
        chain = textwrap.dedent(self.CHAIN)
        wanted = "new.py:_detail uses mask_prose safe_text scrub"
        self.assertEqual([wanted], unreviewed("new.py", chain))
        # The same body in place of the reviewed one, which runs the older readings.
        self.assertEqual(
            ["reading_maps.py:_detail uses mask_prose safe_text scrub"],
            unreviewed("reading_maps.py", chain),
        )

    def test_a_chain_is_found_under_an_alias_in_a_method_or_through_a_callback(self) -> None:
        for source in (
            """
            from .redaction.rows import redact_secrets as mask
            def f(t): return link_hosts.hosts_only(mask(t))
            """,
            """
            def f(t):
                mask = rows.redact_secrets
                return mask(mask(t))
            """,
            """
            _PROMPT_TAG_RE = re.compile("<b>")
            class A:
                def f(self, t): return _PROMPT_TAG_RE.sub("", rows.redact_secrets(t))
            """,
            """
            def f(t):
                def g(u): return rows.safe_text(u, 9)
                return g(prose.mask_prose(t))
            """,
            "def f(t): return list(map(rows.redact_secrets, map(prose.mask_prose, t)))",
        ):
            with self.subTest(source=source):
                self.assertEqual(1, len(unreviewed("new.py", textwrap.dedent(source))))

    def test_one_filter_or_a_local_of_the_same_name_needs_no_review(self) -> None:
        for source in (
            "def f(t): return rows.safe_text(t, 9)",
            "def f(t):\n    scrub = t.strip()\n    return scrub + scrub",
            "def f(t): return t.finished() or t.finished()",
        ):
            with self.subTest(source=source):
                self.assertEqual([], unreviewed("new.py", source))


if __name__ == "__main__":
    unittest.main()
