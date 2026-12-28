"""Which of the reader's own prompts can be offered as a goal or a direction."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, TypedDict

from compass_runtime import (
    annotation_file,
    annotation_records,
    annotation_words,
    codex_holds,
    harness_prompts,
    reading,
    reading_records,
    records,
)
from compass_runtime.redaction import headers, patterns, prose, recognition
from compass_runtime.redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from compass_runtime.config import RuntimeConfig


def direction_floor(
    entry: annotation_records.Annotation | None,
    row: Mapping[str, Any],
    adopt_source: str | None = None,
) -> float | None:
    """The moment a direction must be after to be a later direction of these words.

    The previous page's rule (`nextCockpitLaterDirections`), made draft-aware as
    item 4 of
    [DEC-24](docs/design-reading-a-session.md#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy)
    needs: adopted words by their source time, typed words by
    when those words were saved (`goal_saved_at`, which a lines-only save and
    an added direction leave alone), and with no saved goal the draft's time -- the first prompt,
    else the latest, the order the draft itself is chosen in. A lines-only
    revision still counts as no goal, as it does for the draft. `adopt_source`
    is the prompt a write is about to adopt, whose time is then the floor.
    """
    if adopt_source is not None:
        return prompt_candidate(dict(row), adopt_source)[1]
    latest = entry["revisions"][-1] if entry and entry["revisions"] else None
    if latest and str(latest.get("goal") or "").strip():
        return float(latest.get("goal_source_at") or latest.get("goal_saved_at") or latest["at"])
    # The session's own /goal is the draft ahead of the prompts, and ahead of the control check:
    # a session that opened with `/goal` has no first prompt, and still has this goal.
    text, at = prompt_candidate(dict(row), reading_records.SESSION_GOAL)
    if text and at is not None:
        return at
    # A control-first session drafts nothing, so it has no draft time either (DRC-4766).
    if row.get("first_prompt_control") is True:
        return None
    for source in (records.first_prompt_source(row), "latest-prompt"):
        text, at = prompt_candidate(dict(row), source)
        if text and at is not None:
            return at
    return None


def _direction_later(
    existing: annotation_records.Annotation | None, options: Mapping[str, Any]
) -> bool:
    """Whether the entry being added is later than the words it joins, read under the lock."""
    floor = direction_floor(existing, options.get("row") or {}, options.get("goal_source"))
    at = reading_records.valid_prompt_time(options.get("direction_at"))
    return floor is not None and at is not None and at > floor


def direction_review(
    raw: str, cap: int, *, cut: bool = False, results: recognition.Redactions | None = None
) -> tuple[str, bool, bool]:
    """A later direction's text for the reader to review: `(text, clipped, fits)`.

    Masked by named form first, as a check line is (`prose.mask_prose`),
    because the whole message reaches further than any published summary.
    Then the annotation scrub, so what the page shows is what a save would
    store: redacted before it is bounded, control characters and line breaks as
    spaces, and whitespace runs collapsed so a multi-line direction reads as
    the one line it would become. Nothing is summarised. `fits` is the store's
    own test (`_typed_lines`), so the page cannot promise a save it refuses.
    """
    results = results or recognition.Redactions()
    text, clipped = _base_review(raw, cut=cut, results=results)
    text = redaction_rows.HEADERS.cover(text, raw)
    return (
        text,
        clipped,
        not clipped and annotation_records._typed_lines([text], cap, results=results) == [text],  # noqa: SLF001
    )


def _base_review(raw: str, *, cut: bool, results: recognition.Redactions) -> tuple[str, bool]:
    masked = prose._base_prose(  # noqa: SLF001
        headers.protect_header_sentence(raw), direction=True, results=results
    )
    whole = " ".join(
        redaction_rows._base_text(  # noqa: SLF001
            masked, 2 * len(masked) + 64, expanded=False, results=results
        ).split()
    )
    text = redaction_rows._base_text(  # noqa: SLF001
        whole, annotation_words.DIRECTION_TEXT_CAP_CHARS, expanded=False, results=results
    )
    # A shorter mask can bring an unseen suffix inside the review limit.
    # Keep the earlier cut when its source positions no longer line up.
    if len(raw) > annotation_words.DIRECTION_TEXT_CAP_CHARS and len(masked) < len(raw):
        old = prose._base_prose(  # noqa: SLF001
            headers.protect_header_sentence(raw), direction=True, results=results.earlier
        )
        if old != masked:
            prior = " ".join(
                redaction_rows._base_text(  # noqa: SLF001
                    old, 2 * len(old) + 64, expanded=False, results=results.earlier
                ).split()
            )
            if len(prior) > annotation_words.DIRECTION_TEXT_CAP_CHARS:
                return patterns.SECRET_MARKER, True
    # Raw text at the cap counts as clipped: the record reader already cut the
    # message there (`records.EXTRACT_TEXT_CAP_CHARS`), so `whole` never shows
    # the overflow (wire review F2). A direction of exactly the cap is flagged
    # too, cautiously: saying less was shown than was is the safe error.
    # `cut` is the record reader's own word that less arrived than was typed,
    # for a command that renders shorter than the cap it was cut at.
    clipped = cut or text != whole or len(raw) >= annotation_words.DIRECTION_TEXT_CAP_CHARS
    return text, clipped


def _goal_saved_at(
    last: annotation_records.Revision | None, provenance: Mapping[str, Any], goal: str, stamp: float
) -> annotation_records.GoalSaved:
    """The typed-goal save time a new revision stores: carried while the words stand."""
    if provenance or not goal.strip():
        return {}
    if last is not None and not annotation_records._provenance(last) and last["goal"] == goal:  # noqa: SLF001
        # Clamped: `time.time()` can step back between two saves, and a save
        # time after its own revision is refused on read (`_goal_saved`),
        # which would make the whole entry unreadable.
        return {"goal_saved_at": min(float(last.get("goal_saved_at") or last["at"]), stamp)}
    return {"goal_saved_at": stamp}


def _window_after(
    last: annotation_records.Revision,
    provenance: Mapping[str, Any],
    typed: Any,
    stamp: float,
    *,
    restart: bool,
) -> annotation_records.Window:
    """The window start a later revision stores: the one before it, unless the reader restarts.

    Editing the goal, adopting a prompt or a direction, and saving a line all
    keep the start the reading already had, so work done toward the earlier
    words stays read. `restart` is the reader's explicit Read from now, and
    opens a window as a first save does, and so does the first save that
    carries a goal over a revision holding lines alone: a line saved before any
    goal is not the start of the work. The carried start is clamped to the
    save, because a clock that stepped back would otherwise store a start
    after its own revision, which is refused on read.
    """
    if restart:
        return _opened(provenance, typed, stamp)
    saved = reading_records.valid_prompt_time(stamp)
    carried = reading_records.valid_prompt_time(last.get("window_start") or last["at"])
    if saved is None or carried is None:
        return {}
    return {"window_start": min(carried, saved)}


def _opened(provenance: Mapping[str, Any], typed: Any, stamp: float) -> annotation_records.Window:
    """The window start a window-opening save stores: the words' own time.

    Adopted words open at their source time, and new typed words at `typed`,
    else at the save. A stamp that is not itself a moment stores nothing, so the
    revision still reads back. Only a first save and Read from now reach this; a
    later save carries the start before it (`_window_after`).
    """
    saved = reading_records.valid_prompt_time(stamp)
    if saved is None:
        return {}
    source_at = provenance.get("goal_source_at")
    at = reading_records.valid_prompt_time(typed if source_at is None else source_at)
    return {"window_start": at if at is not None and at <= saved else saved}


def _first_prompt_words(row: dict[str, Any], source: str) -> tuple[Any, Any]:
    """The first prompt's words and time for `prompt_candidate`, or `("", None)`."""
    # The first prompt resolves under one source only: a message another session sent is never
    # adopted as the reader's own first prompt, nor a typed one as sent (#1354).
    if source != records.first_prompt_source(row):
        return "", None
    # A correction the reader copied from Compass is not their goal (DRC-4678), nor is a
    # harness control the session opened with (DRC-4766).
    if reading.prompt_copied(row, "first_prompt") or row.get("first_prompt_control") is True:
        return "", None
    return row.get("first_prompt"), row.get("first_prompt_at")


def latest_codex_words(row: Mapping[str, Any]) -> Any:
    """The newest Codex prompt as the reader typed it, which the title shows without its marks."""
    return row.get("title_prompt") or row.get("title")


def prompt_candidate(row: dict[str, Any], source: str) -> tuple[str, float | None]:
    """Resolve the producer's source, never a client-authored goal or observer text."""
    harness = row.get("harness")
    # Antigravity offers its `/goal` and nothing else: its prompts are not adopted.
    if (
        harness not in {"claude", "codex"}
        and not (
            source == reading_records.SESSION_GOAL and harness in records.SESSION_GOAL_HARNESSES
        )
    ) or codex_holds.prompt_held(row, source):
        return "", None
    if source in {"first-prompt", records.PROMPT_SENT}:
        text, at = _first_prompt_words(row, source)
    elif source == "latest-prompt" and harness == "claude":
        instruction = records.as_dict(row.get("instruction"))
        if instruction.get("label") != "asked" or reading.prompt_copied(row, "instruction"):
            return "", None
        text, at = instruction.get("text"), instruction.get("at")
    elif source == "latest-prompt" and row.get("prompt_states_work") is True:
        text, at = latest_codex_words(row), row.get("prompt_at")
    elif source == reading_records.SESSION_GOAL and harness in records.SESSION_GOAL_HARNESSES:
        goal = records.as_dict(row.get("session_goal"))
        # The excerpt where the goal is longer than the Goal field holds, so the words the page
        # offers, the words an adoption names and the words the store keeps are one string.
        text, at = goal.get("offered") or goal.get("text"), goal.get("at")
    else:
        return "", None
    if (
        harness == "codex"
        and source in codex_holds.SOURCE_FIELDS
        and codex_holds.NATIVE_FIELDS in row
    ):
        reference = codex_holds.prompt_reference(row, source)
        at = reference["at"] if reference is not None else None
    return (text if isinstance(text, str) else "", reading_records.valid_prompt_time(at))


# How many of the reader's own prompts "Use your prompt" may offer (owner, Q7,
# 2026-10-01): the first, then the most recent, deduplicated, up to five.
PROMPT_CHOICES_CAP = 5
# The harnesses whose prompts may be adopted at all, as `prompt_candidate` reads.
ADOPTION_HARNESSES = ("claude", "codex")


class PromptChoice(TypedDict):
    """One prompt the reader may adopt as the goal: its fact, its own time, its words.

    `cut` says the words are longer than the goal may hold, so `text` is an
    excerpt and the page must say so, item 2 of
    [DEC-24](docs/design-reading-a-session.md#dec-24-your-intent-is-a-drafted-goal-and-a-checklist-and-a-correction-is-yours-to-copy).
    """

    fact_id: str
    at: float
    text: str
    cut: bool


def prompt_choice(
    fact_id: str, at: float, words: str, cap: int, *, cut: bool = False
) -> PromptChoice | None:
    """Mask source words before folding and bounding every offered goal choice."""
    reviewed, clipped = _base_review(words, cut=cut, results=recognition.Redactions())
    text = redaction_rows._base_text(reviewed, cap).strip()  # noqa: SLF001
    if not text or harness_prompts.harness_control(text):
        return None
    return {
        "fact_id": fact_id,
        "at": at,
        "text": redaction_rows.HEADERS.cover(text, words),
        "cut": clipped or text != reviewed,
    }


def prompt_choices(
    row: Mapping[str, Any], facts: Iterable[Mapping[str, Any]], cap: int
) -> list[PromptChoice]:
    """The reader's own prompts this session may adopt, first then most recent, or [].

    Owner ruling Q7, 2026-10-01, recorded in
    docs/design-reading-a-session.md#amended-2026-10-01-up-to-five-of-your-prompts-may-be-chosen.
    From the observed record's person-authored
    messages for THIS session, each resolved whole for the private goal menu,
    with named forms masked before raw separators are folded. Clipped to the
    goal's cap through `prompt_choice`, so the text offered is the text
    an adoption stores. Refused exactly as the first-prompt draft refuses: a
    correction copied from Compass, a harness control, and a local command
    (which the record already publishes with no words, so it never arrives).
    One function for the page and the adoption, so a choice the server would
    refuse is never offered and one it offers is never refused.

    Not stored and not in history: the list rides on the focused project
    context only, and only an adopted choice's words become `annotation_goal`,
    the path the first and latest prompt already take.
    """
    harness, sid = row.get("harness"), row.get("sid")
    if harness not in ADOPTION_HARNESSES:
        return []
    found: list[PromptChoice] = []
    for fact in facts:
        if (
            not isinstance(fact, dict)
            or fact.get("type") != "user_message"
            or fact.get("source_session") != {"harness": harness, "sid": sid}
            or reading_records.author_of(fact) != reading_records.AUTHOR_PERSON
            or fact.get(codex_holds.HELD_FLAG) is True
        ):
            continue
        at = reading_records.valid_prompt_time(fact.get("at"))
        words = fact.get(reading_records.WORDS_FIELD)
        fact_id = fact.get("fact_id")
        if at is None or not isinstance(words, str) or not isinstance(fact_id, str) or not fact_id:
            continue
        choice = prompt_choice(
            fact_id, at, words, cap, cut=fact.get(records.GOAL_SOURCE_CUT_FIELD) is True
        )
        if choice is not None:
            found.append(choice)
    found.sort(key=lambda choice: choice["at"])
    ordered = found[:1] + sorted(found[1:], key=lambda choice: choice["at"], reverse=True)
    choices: list[PromptChoice] = []
    for choice in ordered:
        if any(kept["text"] == choice["text"] for kept in choices):
            continue
        choices.append(choice)
        if len(choices) == PROMPT_CHOICES_CAP:
            break
    return choices


def _held_save_source(
    config: RuntimeConfig,
    sid: str,
    existing: annotation_records.Annotation | None,
    options: Mapping[str, Any],
) -> bool:
    sources = list(options.get("native_sources", ()))
    if "direction_at" in options:
        sources.append(options.get("direction_source"))
    if not sources:
        return False
    windows = codex_holds.before_save(config, sid, annotation_file._hold_completion(existing))  # noqa: SLF001
    displayed = options.get("displayed_prompt_source")
    if displayed is not None and codex_holds.held(windows, displayed):
        return True
    references = [codex_holds.native_reference(source) for source in sources]
    if any(codex_holds.held(windows, ref) for ref in references):
        return True
    lookup = options.get("native_source_lookup")
    if lookup is None:
        return False
    native = [codex_holds.fact_reference(fact, sid) for fact in lookup()]
    return any(native.count(ref) != 1 for ref in references)
