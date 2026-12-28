"""What a collection does to the rows, and the words beside them, before publishing."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from . import (
    annotation_file,
    annotation_records,
    annotation_view,
    annotation_words,
    deliveries,
    departures,
    dismissals,
    observer,
    reading_ledger,
    reading_policy,
    reading_route,
    reading_wording,
    records,
)
from .redaction import rows as redaction_rows

if TYPE_CHECKING:
    from collections.abc import Mapping

    from .config import RuntimeConfig
    from .sessions import Session


# Transport tokens are closed here, over producer-owned sentences. The in-process rows and
# focused session route stay self-contained, including the footer's collection below.
_BOARD_EXPLANATIONS = {
    "why:never-checked": departures.NEVER_CHECKED,
    "why:nothing-departed": departures.NOTHING_DEPARTED,
    "why:session-exhausted": departures.SESSION_EXHAUSTED,
    "why:day-exhausted": departures.DAY_EXHAUSTED,
    "why:goal-absent": annotation_records.NO_GOAL_TYPED,
    "why:lines-absent": annotation_records.NO_LINES_TYPED,
    "why:discarded": annotation_words.DISCARDED_GOAL,
    "why:discard-record": annotation_words.DISCARD_RECORD,
    "why:annotation-prefix": annotation_records.BINDING_BY_PREFIX,
    "why:raise-unknown": deliveries.NO_RECORD,
    "why:raise-absent": deliveries.NO_RAISE_RECORDED,
    "why:departure-raise-absent": deliveries.NO_RAISE_BY_LANE[deliveries.LANE_DEPARTURE],
    "why:raise-mixed": deliveries.MIXED_OUTCOMES,
    "why:raise-prefix": deliveries.BINDING_BY_PREFIX,
    "why:browser-unreported": deliveries.BROWSER_LANE_UNREPORTED,
    **{f"why:delivery-{token}": sentence for token, sentence in deliveries.DELIVERY.items()},
    **{
        f"why:press-{reason}-{acquisition}": reading_ledger.withheld_sentence(
            reason, {"harness": "claude", "acquisition": acquisition}
        )
        for reason in reading_ledger.PRESS_WITHHELD
        for acquisition in ("event", "poll")
    },
}


_STATE_RANK: Final = {"needs_input": 0, "working": 1, "idle": 2}


def row_order(session: Session) -> tuple[int, float, str]:
    """Where a row sits in the published payload: state, then wait, then id.

    Session id as the last tiebreaker (not last_activity) so rows don't reshuffle
    on every refresh while sessions are generating.

    The middle key is the gate queue: blocked rows arrive longest-blocked first,
    because session id is an arbitrary order to be stopped in and the gate that
    has held someone up longest is the one still costing something. It ranks on
    the timestamp rather than on the elapsed wait so that the order cannot churn
    as every row in it waits longer.

    `last_activity` stands in where a wait carries no `blocked_since`: only the
    Claude, Copilot and Cursor collectors and the event overlays set that field,
    and a harness without it must still take a place in the queue rather than
    sorting to the front on a zero.
    """
    wait = 0.0
    if session["state"] == "needs_input":
        wait = float(session.get("blocked_since") or session.get("last_activity") or 0)
    return (_STATE_RANK.get(session["state"], 3), wait, str(session["sid"]))


def _keep_wait_detail(session: Session, patch: Mapping[str, Any]) -> Mapping[str, Any]:
    """The patch, minus a `state_detail` that would blank a standing wait.

    No overlay constructor sets `detail`, so every needs-input patch carries
    None, and applying it erased whatever the collector had found. For a Claude
    row that is the open question itself, which is the one thing a person
    stopped at a gate wants to read.

    Narrow on purpose. It applies only when the row was already Needs input and
    stays Needs input, because the overlay is then agreeing about the state and
    disagreeing about nothing. Working and Idle must keep clearing the field, or
    a working detail such as `running Bash` follows the row into a wait, and a
    question that has been answered outlives the overlay that retired it.
    """
    if session.get("state") != "needs_input" or patch.get("state") != "needs_input":
        return patch
    if patch.get("state_detail") is not None or not session.get("state_detail"):
        return patch
    return {key: value for key, value in patch.items() if key != "state_detail"}


def _wait_popup_body(session: Session) -> str:
    """The popup body for a gated row: its project, and what it is waiting on.

    The page's notifier composes the same two fields with the same fallback, and the two
    must agree because either layer may be the one that delivers a given gate.
    The fallback is not decoration: no overlay constructor sets `detail`, so
    every needs-input patch from the event lane carries None, and that lane is
    the whole of how a Codex gate is detected. Composing here also means
    `maybe_popup`'s own default can never fire — an f-string is truthy — so the
    empty case has to be answered before the call.
    """
    return f"[{session.get('project')}] {session.get('state_detail') or 'needs your input'}"


def _subtract_dismissed(
    out_sessions: list[Session],
    cleared_marks: tuple[dismissals.Dismissal, ...],
) -> tuple[list[Session], int]:
    """The rows no standing dismissal covers, and how many it removed.

    Called after the overlays and before the display ids, and both halves
    matter. After, because `_apply_overlays` ends in `note_rows`, which expires
    any overlay whose key was not reported — subtract first and a dismissed
    session that comes back has lost its pending permission overlay. Before
    `assign_display_ids`, so the id widths describe the rows actually on screen.

    A count and not a filtered flag, because a dismissal silences an alert
    through `maybe_popup`'s own gate rather than by hiding the row from it. See
    [D-3](docs/design-dismissals.md#d-3).
    """
    kept = [
        session
        for session in out_sessions
        if not dismissals.holds(
            cleared_marks,
            str(session["harness"]),
            str(session["sid"]),
            float(session.get("last_activity") or 0.0),
        )
    ]
    return kept, len(out_sessions) - len(kept)


# The published fields that never pass through `rows.safe_text`, and the
# nested lists that hold more of them. A table rather than a block per field:
# four blocks are what let `state_detail` and `subagents[].name` be forgotten,
# and a line in a list is harder to leave out than a paragraph of loop.
#
# `state_detail` earns its place twice over. It is built by hand from the same
# transcript text — an in-progress task's `activeForm` is copied into it BEFORE
# the sweep runs — and it is read at ten render sites across six web files,
# including notification text, which can leave the page through the native or
# browser notifier.
_RAW_ROW_TEXT: Final = (
    "title",
    "title_prompt",
    "last_prompt",
    "state_detail",
    "project",
    "project_key",
    "project_name",
    "worktree",
)
_ROW_LABELS: Final = frozenset({"project", "project_key", "project_name"})

# `(the row field holding a list of dicts, the keys inside each one)`.
#
# A task subject is the agent's wording rather than the operator's, so it is not
# prompt-derived in the sense DRC-4267 uses; it is here because a todo written
# from a prompt that held a key can quote it. A subagent name is operator text
# outright on four harnesses: opencode publishes the child session's own TITLE
# there, the same string this sweep redacts when that session is a parent row,
# and goose, codex and claude slice theirs out of the record with no `safe_text`
# in the way.
#
# `parent` is the same string as `name` one key over: DRC-4344 added it from the
# same `agentName` slice and did not add it here, so one key came back redacted
# and the other raw. That is the third field on this element left out on a
# second reading, after `state_detail` and `name`, which is the whole argument
# for the table.
_RAW_NESTED_TEXT: Final = (
    ("tasks", ("subject", "activeForm")),
    ("subagents", ("name", "parent")),
)


def _redact_in_place(holder: dict[str, Any], keys: tuple[str, ...]) -> None:
    for key in keys:
        value = holder.get(key)
        if isinstance(value, str) and value:
            masked = (
                redaction_rows.redact_label_secrets
                if key in _ROW_LABELS
                else redaction_rows.redact_secrets
            )
            holder[key] = masked(value)


def _redact_published_text(rows: list[Session]) -> list[Session]:
    """Credential shapes out of the row fields that carry operator text.

    `rows.safe_text` redacts on the way through and most published strings
    pass through it, but the fields swept here do not: the collectors build them
    out of the transcript by hand and bound them with a slice. Ten call sites
    would be ten chances for the eleventh harness to be forgotten, which is how
    `last_prompt` came to be published raw in the first place, so the sweep runs
    once over the assembled rows instead. A collector added later is covered
    without being asked.

    Adding a field to the tables above is cheap and leaving one out is not, so
    the bar is "could a collector ever put transcript text in it", not "does one
    today". `state_detail` and `subagents[].name` were both left out on that
    second reading and both were measured publishing a credential run unmarked.

    Placed before the overlays only because it can be: an overlay patches state,
    never a title (see `events`). It is before `_notify_waits` deliberately — a
    native popup is a screen exposure exactly as the card is.

    `redact_secrets` rather than `safe_text`, because these fields are published
    raw by design and this is not the change that starts scrubbing their control
    characters.

    It mutates, and returns the list it was handed so the caller can chain. The
    return value exists for that and nothing else.
    """
    for row in rows:
        _redact_in_place(row, _RAW_ROW_TEXT)
        instruction = row.get("instruction")
        if isinstance(instruction, dict):
            _redact_in_place(instruction, ("text",))
        for field, keys in _RAW_NESTED_TEXT:
            for item in row.get(field) or ():
                if isinstance(item, dict):
                    _redact_in_place(item, keys)
    return rows


# The width `sessions.base_session` truncates a display id to. An identity no
# longer than this is display-length, which is not proof it was truncated but is
# proof it cannot be shown to be unique.
_DISPLAY_ID_FLOOR = annotation_words.DISPLAY_ID_FLOOR


def _withdraw_stale_finality(row: Session, assessment: object) -> None:
    """Retract a `final` reading whose session end is no longer published.

    Derived at publish time rather than stored, so it corrects itself in both
    directions: `events.reduce_overlays` nulls `ended_at` on a working overlay
    by design, and an `ended_at` that comes back restores finality on the next
    collection. A stored flag would have to be un-stored by something, and
    nothing would.

    "Final" is a durable claim about a session id, not a terminal state of the
    page. A reading that called a session finished, on a row that no longer
    says it finished, is the one claim here a reader cannot check for
    themselves.
    """
    if not isinstance(assessment, dict) or assessment.get("scope") != reading_wording.SCOPE_FINAL:
        return
    ended = records.norm_epoch(row.get("ended_at"))
    if ended and ended == records.norm_epoch(assessment.get("ended_at_read")):
        return
    assessment["scope"] = reading_wording.SCOPE_WITHDRAWN
    assessment["scope_text"] = reading_wording.SCOPE_TEXT[reading_wording.SCOPE_WITHDRAWN]


def _identity_is_a_prefix(row: Session) -> bool:
    """Whether this row's `sid` is a truncation rather than a whole identity.

    Two ways an identity fails to be provably unique, and the second is the one
    a length comparison alone missed. `resume_id` is the harness's own full
    identity where it publishes one, and a longer one that starts with the sid
    means the sid is a truncation: `collectors/claude.py` hands `base_session`
    the transcript stem's first eight characters, so every Claude row is this
    case, which is the hazard DRC-4508 named. A Claude row that reached the
    collector loop from the task store has no transcript and therefore no
    `resume_id` at all, while its sid is still the display prefix, so an
    identity at most display-length is the second arm.

    Shared by the annotation and the delivery attach, because both bind stored
    records to a row by the same key and two copies of this rule would drift.
    """
    sid = row.get("sid")
    resume = row.get("resume_id")
    return isinstance(sid, str) and (
        (isinstance(resume, str) and len(resume) > len(sid) and resume.startswith(sid))
        or len(sid) <= _DISPLAY_ID_FLOOR
    )


def _attach_cached_goals(config: RuntimeConfig, rows: list[Session]) -> None:
    # Only published board rows incur a bounded sidecar read. The saved line
    # never participates in annotation history or in a freshness assessment.
    for row in rows:
        row["cached_deterministic_goal"] = observer.cached_deterministic_goal(
            config, row["harness"], row["sid"]
        )


def _attach_annotations(  # noqa: PLR0913 - collection inputs and independent store refusals
    rows: list[Session],
    entries: tuple[annotation_records.Annotation, ...],
    *,
    now: float | None = None,
    settle_sec: float = 0.0,
    held: frozenset[tuple[str, str]] = frozenset(),
    damaged: frozenset[tuple[str, str]] = frozenset(),
    codex_collisions: frozenset[str] = frozenset(),
    codex_unverified: frozenset[str] = frozenset(),
    codex_undeclared: frozenset[str] = frozenset(),
    unproven: frozenset[str] = frozenset(),
    claude_owners: Mapping[str, str | None] | None = None,
    configured_prompt_bytes: int | None = None,
) -> None:
    """Put what the reader typed onto every row, including the rows with none.

    Every row, not only the annotated ones. A missing key renders as
    `undefined`, which is the blank the board's first rule forbids; an absence
    has to arrive as an absence carrying its reason. `annotation_view.published`
    owns that wording so three surfaces cannot word it three ways.

    Claude Code publishes a short `sid`. Check the stored owner against the
    row too, since collection and reading the store can see different files.

    `now` also publishes `reading_eligibility`, the press-time withhold the
    reading route would answer with (`reading_ledger.press_eligibility`). Here and not
    earlier because it reads `state`, `finished_at` and `ended_at`, which only
    `_apply_overlays` writes, and the entry's revisions, which this pass finds.
    The stop it rests on is `reading_ledger.observed_stop`'s, which also reads the
    collector's `turn_end_at`, so the board, the press and the job read one.
    None leaves the declared None: annotations are off and nothing can be read.
    """
    for row in rows:
        sid = row.get("sid", "")
        harness = row.get("harness")
        entry = annotation_file.find(entries, harness, sid)
        unreadable = entry is None and annotation_file.held_key(held, harness, sid)
        binding = annotation_words.BINDING_EXACT
        if harness == "codex" and isinstance(sid, str) and sid.strip() in codex_collisions:
            entry, binding, unreadable = None, annotation_words.CODEX_ID_COLLISION, True
        elif harness == "codex" and sid in codex_unverified:
            entry, unreadable = None, True
            binding = annotation_file.codex_advice(sid, codex_undeclared)
        elif refusal := annotation_records.session_id_refusal(harness, sid):
            binding, unreadable = refusal, True
        elif annotation_file.claude_prefix(harness, sid) and (
            claude_owners is not None or entry or unreadable
        ):
            native = row.get("resume_id")
            if (
                sid in unproven
                or (claude_owners is not None and (not native or not claude_owners.get(sid)))
                or (
                    entry
                    and (not entry.get("claude_id") or (native and entry["claude_id"] != native))
                )
            ):
                entry = None
                binding, unreadable = annotation_words.CLAUDE_ID_UNPROVEN, True
        elif _identity_is_a_prefix(row):
            binding = annotation_records.BINDING_BY_PREFIX
        if now is not None:
            row["reading_eligibility"] = reading_ledger.press_eligibility(
                row,
                entry["revisions"] if entry else (),
                now=now,
                settle_sec=settle_sec,
                has_reading=bool(entry and entry.get("assessment")),
            )
        published = annotation_view.published(
            entry,
            binding_why=binding,
            held=unreadable,
            damaged=unreadable and annotation_file.held_key(damaged, harness, sid),
            configured_prompt_bytes=configured_prompt_bytes,
        )
        _withdraw_stale_finality(row, published.get("assessment"))
        # Prefixed and flat rather than nested, for the reason `base_session`
        # declares them that way: the history allowlist admits field names, and
        # a name cannot reach inside a mapping.
        for name, value in published.items():
            row[f"annotation_{name}"] = value
        row.update(annotation_view.published_group(entry))


def _settle_stopped_session(session: Session) -> None:
    harness = session["harness"]
    if harness not in {"claude", "codex"}:
        return
    stopped_states = {"working", "idle"} if harness == "codex" else {"working"}
    if session.get("ended_at") or (
        session.get("finished_at") and session["state"] in stopped_states
    ):
        # The reducer guards remembered Stops and lets acknowledged background
        # work retire them. An unanswered foreground tool cannot do that.
        detail = (
            session["state_detail"]
            if harness == "codex" and session["state"] == "idle"
            else "awaiting your message"
        )
        session.update(
            state="idle",
            state_detail=detail,
            active=False,
            blocked_since=None,
            work_in_flight_until=None,
        )


def _work_activity(session: Session) -> float:
    """The activity that retires an observed stop or end: `work_activity`, else `last_activity`.

    Claude's collector publishes `work_activity`, which reads the parent
    transcript by its newest conversation record so a bookkeeping append does
    not retire a stop (DRC-4770). A collector that does not publish it leaves
    None, and the whole-tree `last_activity` stands, as it always did.
    """
    work = session.get("work_activity")
    if isinstance(work, (int, float)) and not isinstance(work, bool):
        return float(work)
    return float(session.get("last_activity") or 0.0)


def _reading_permissions(config: RuntimeConfig, rows: list[Session], now: float) -> dict[str, Any]:
    answer = reading_policy.status(config, now=now, destinations=reading_route.destinations())
    routes = reading_route.resolve_all(
        (str(row.get("harness") or "") for row in rows), config=config
    )
    return {
        "reading": answer,
        "reading_routes": {
            harness: {
                **route,
                "notice_due": reading_policy.notice_due(
                    answer,
                    kind="reading",
                    provider=str(route.get("provider") or ""),
                    destination=str(route.get("words_destination") or ""),
                    tool_output=str(route.get("destination") or ""),
                    content=reading_policy.CONTENT_VERSION
                    if harness in reading_route.AGENT_MESSAGE_HARNESSES
                    else reading_policy.WORDS_CONTENT_VERSION,
                ),
            }
            for harness, route in routes.items()
        },
    }
