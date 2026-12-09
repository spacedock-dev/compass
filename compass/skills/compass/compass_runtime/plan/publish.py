"""Project admitted plan rows onto the loopback response."""

from __future__ import annotations

import contextlib
import json
import os
import re
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import cache
from itertools import pairwise
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, Literal, NamedTuple

from compass_runtime import io, records
from compass_runtime.terminal_sessions import _FLAG_OR_TAG, _LINE_CONTROLS, _UNSAFE

from . import (
    grammar,
    links,
    markdown,
    model,
    readers,
    session_join,
    settings,
    summary_states,
    tracker_cli,
    tracker_source,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from compass_runtime.config import RuntimeConfig
    from compass_runtime.snapshot import PlanSessions
    from compass_runtime.state import RuntimeState

    from .tracker_refresh import Observation, TrackerRefresh
    from .tracker_source import Declaration

PLAN_FIELDS: Final = (
    "state",
    "goals",
    "lanes",
    "asks",
    "trackerAsks",
    "trackerAsksEnabled",
    "trackerAsksFreshForMs",
    "design",
    "tracker",
    "inventory",
    "diagrams",
    "sources",
    "logRejected",
    "trackerRead",
    "unreadSessionStores",
    "limits",
)
# Published plan fields in SECURITY.md and the Work map design record own these wire shapes.
PLAN_ITEM_FIELDS: Final = MappingProxyType(
    {
        "goals": frozenset(
            {
                "id",
                "title",
                "doneWhen",
                "lanes",
                "steps",
                "proposal",
                "date",
                "additionalDates",
                "itemCap",
                "stepsReason",
            }
        ),
        "goals.steps": frozenset({"n", "name", "doneWhen", "items"}),
        "lanes": frozenset(
            {
                "id",
                "title",
                "doneWhen",
                "state",
                "reason",
                "date",
                "additionalDates",
                "sessions",
                "sessionsReason",
                "link",
                "waitsOn",
                "waitsOnOmitted",
                "summary",
                "checklist",
            }
        ),
        "lanes.sessions": frozenset({"key", "linkedBy"}),
        "lanes.checklist": frozenset({"text", "checked"}),
        "asks": frozenset({"id", "text", "at", "timeLabel", "source", "lane"}),
        "asks.lane": frozenset({"id", "title"}),
        "trackerAsks": frozenset(
            {"title", "linkHost", "source", "lane", "goals", "link", "kind", "itemId"}
        ),
        "design": frozenset({"title", "summary", "decided", "source", "date"}),
        "tracker": frozenset({"title", "group", "source", "date"}),
        "inventory": frozenset({"title", "group", "source", "date"}),
        "diagrams": frozenset({"title", "caption", "kind", "source", "date", "linkHosts", "body"}),
        "trackerRead": frozenset(
            {"freshForMs", "localGoals", "localLanes", "localSources", "updates"}
        ),
        "trackerRead.update": frozenset({"freshForMs", "goals", "lanes", "sources"}),
        "trackerRead.changes": frozenset({"remove", "upsert"}),
        "date": frozenset({"label", "at"}),
        "sources": frozenset(
            {"label", "kind", "fileLabel", "position", "state", "reason", "link", "itemCap"}
        ),
    }
)
# A lane's state is one of these, or null when no single primary tracker row names the lane.
LANE_STATES: Final = (*settings.BOARD_GROUPS, markdown.STATUS_UNKNOWN)
LIMITS: Final = (
    "Compass cannot detect health information or confidential text typed into these sources."
)
_TEXT_CHARS = 512
_MAX_STEP_NUMBER = (1 << 53) - 1
_DIAGRAM_CHARS = 8192
_DIAGRAM_HOSTS = 32


def _cap(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = limit - len(records.CUT_MARK)
    marker = records.SECRET_MARKER
    start = text.find(marker, max(0, cut - len(marker) + 1), cut + len(marker) - 1)
    return text[: start if start != -1 else cut] + records.CUT_MARK


def _strip_controls(value: str) -> str:
    visible = _UNSAFE.sub("", _FLAG_OR_TAG.sub(r"\1", value))
    return "\n".join(_LINE_CONTROLS.sub("", line) for line in visible.split("\n"))


def _link_labels(text: str, hosts: tuple[str, ...]) -> str:
    for host in sorted(hosts, key=len, reverse=True):
        text = text.replace(host, "[link]")
    return text


def _text(value: str | None) -> str | None:
    if value is None:
        return None
    # Stripping can join a credential or link into a recognizable shape.
    visible = _strip_controls(value)
    text, hosts = records.hosts_only(records.redact_secrets(visible))
    if visible != value:
        original, _ = records.hosts_only(records.redact_secrets(value))
        if original != value:
            kept = _strip_controls(original)
            # An unnamed destination can conceal a wider span than a named one.
            # Accept newly visible host labels only where the surrounding output agrees.
            if _link_labels(text, hosts) != _link_labels(kept, hosts):
                text, _ = records.hosts_only(records.redact_secrets(kept))
    return _cap(text, _TEXT_CHARS)


type _TextProjection = Callable[[str | None], str | None]


def _display_label(value: str | None, text: _TextProjection = _text) -> str | None:
    label = text(value)
    return "Untitled" if label is not None and not label.strip() else label


# A slash inside an ordinary branch can separate names. These rooted directory
# prefixes distinguish paths pasted after an issue segment from ordinary slashes.
_BRANCH_PATH = re.compile(
    r"/(?:Users|home|root|private|tmp|var|etc|opt|mnt|srv|run|media|Volumes|"
    r"Library|Applications|System|dev|proc|sys|usr|bin|sbin|data)/",
    re.IGNORECASE,
)
_ABSOLUTE_PATH = re.compile(
    r"""(?<![\w/])/(?!/)[^\s/]|(?<![\w:/])//[^\s/]|(?<!\w)(?:[a-z]:[/\\]|\\\\|file:/)""",
    re.IGNORECASE,
)


def _explanation(value: str | None, text: _TextProjection = _text) -> str | None:
    if value is None or _ABSOLUTE_PATH.search(value):
        return None
    return text(value)


def _date(
    value: model.ItemDate | None, text: _TextProjection = _text
) -> dict[str, str | None] | None:
    if value is None:
        return None
    return {"label": value.label, "at": text(value.value)}


def _source(source: model.Source) -> dict[str, str | int | None]:
    return {
        "label": "Source" if grammar.is_path_shaped_label(source.label) else _text(source.label),
        "kind": source.display_kind,
        "fileLabel": _text(source.file_label)
        if source.file_label is not None and not grammar.is_path_shaped_label(source.file_label)
        else None,
        "position": source.position,
        "state": "ok" if source.reason is None else "refused",
        "reason": source.reason,
        # File, folder and brief sources are local: there is no tracker page to open.
        "link": None,
    }


def _item(item: model.Item) -> dict[str, Any]:
    return {
        "title": _text(item.title),
        "group": item.status,
        "source": _text(item.origin.source.label),
        "date": _date(item.origin.date),
    }


def _diagram(diagram: model.Diagram) -> dict[str, Any]:
    body, body_hosts = records.hosts_only(records.redact_secrets(diagram.unredacted_body))
    caption, caption_hosts = records.hosts_only(records.redact_secrets(diagram.caption))
    return {
        "title": _cap(caption, _TEXT_CHARS),
        "caption": _cap(caption, _TEXT_CHARS),
        "kind": diagram.kind,
        "source": _text(diagram.origin.source.label),
        "date": _date(diagram.origin.date),
        "linkHosts": list(dict.fromkeys((*caption_hosts, *body_hosts)))[:_DIAGRAM_HOSTS],
        "body": _cap(body, _DIAGRAM_CHARS),
    }


type _SessionReference = str | dict[str, str]


class _Join(NamedTuple):
    sessions: list[_SessionReference] | None
    absence: str | None
    waiting_harness: str | None = None


_NO_JOIN = _Join(None, session_join.CANNOT_MATCH)

type _Checkout = Callable[[str], io.PlanCheckout | None]


def _session_key(harness: str, sid: str) -> str | None:
    if _text(harness) != harness or _text(sid) != sid:
        return None
    # Same wire key as the board's sessionKey helper.
    key = "session:" + json.dumps([harness, sid], ensure_ascii=False, separators=(",", ":"))
    return key if len(key) <= _TEXT_CHARS else None


def _branch_lanes(
    found: io.PlanCheckout, issues: dict[str, model.IssueRef], evidence: dict[str, bool]
) -> set[str]:
    for slug, issue in issues.items():
        evidence[slug] = evidence[slug] or session_join.has_evidence(found, issue)
    return session_join.named_lanes(found, issues)


def _checkout_lanes(
    found: io.PlanCheckout | None,
    issues: dict[str, model.IssueRef],
    evidence: dict[str, bool],
    incomplete: set[str],
) -> set[str]:
    if found is None:
        # An unreadable checkout might name any tracker lane.
        incomplete.update(issues)
        return set()
    if not found.branch_read:
        # An unread branch might name any lane its repository allows, and no other.
        incomplete.update(
            slug for slug, issue in issues.items() if session_join.could_name(found, issue)
        )
        return set()
    maybe = session_join.unsure_lanes(found, issues)
    named = _branch_lanes(found, issues, evidence)
    if maybe:
        # Its branch names a GitHub lane in a repository Compass cannot place, so the session
        # may be working on that lane or on any lane the branch also names.
        incomplete.update(maybe | named)
        return set()
    return named


def _settled(
    matched: dict[str, list[_SessionReference]],
    waiting: dict[str, str],
    evidence: dict[str, bool],
    unsure: set[str],
    incomplete: set[str],
) -> dict[str, _Join]:
    joins: dict[str, _Join] = {}
    for slug, keys in matched.items():
        if slug in incomplete:
            joins[slug] = _Join(keys or None, session_join.CANNOT_MATCH, waiting.get(slug))
        elif keys:
            joins[slug] = _Join(keys, None, waiting.get(slug))
        elif evidence[slug] and slug not in unsure:
            joins[slug] = _Join([], session_join.NONE_FOUND)
        else:
            # Nothing could have named this lane, or a session Compass could not place might
            # belong to it.
            joins[slug] = _NO_JOIN
    return joins


def _folder_reasons(lanes: tuple[model.Lane, ...]) -> dict[str, str]:
    reasons = {}
    for lane in lanes:
        if lane.folder is None or not (name := os.path.basename(lane.folder.path)):
            continue
        reasons[lane.slug] = (
            f"Its folder matches the lane_folders entry {lane.slug} ({name})."
            if lane.tracker_folder
            else f"Its folder matches the plan file folder {name}."
        )
    return reasons


def _linked_by(branch: str | None, edited: str | None, other: str | None) -> str | None:
    """The explanation a join publishes: the branch that named the issue, else `other`.

    A branch that looks like a path publishes none, since it may name a private folder.
    """
    shown = branch or edited
    if shown and _BRANCH_PATH.search(shown):
        return None
    if branch:
        return _explanation(f"Its branch {branch} names this issue.")
    if edited:
        return _explanation(f"It edited files on branch {edited}, which names this issue.")
    return _explanation(other)


def _edited_lanes(
    edited: tuple[str, ...],
    issues: dict[str, model.IssueRef],
    evidence: dict[str, bool],
    incomplete: set[str],
    ancestry: Callable[[str], frozenset[tuple[int, int]] | None],
    checkout: _Checkout | None,
) -> dict[str, str]:
    """The lanes the checkouts of a running session's edited files name, each with its branch.

    A file the session or its subagents wrote places the session in that file's checkout as its
    own folder does (owner ruling, 2026-12-07). Each checkout is read under the same rules: a
    private or gone folder names nothing, and one Compass cannot look up or read might name any
    tracker lane. The edits are a sample, the transcript's tail and its recent subagents, so a
    checkout they reach joins its lane but is no evidence that the session works on no other.
    """
    if checkout is None:
        if edited:
            incomplete.update(issues)
        return {}
    named: dict[str, str] = {}
    for folder in edited:
        reach = ancestry(folder)
        if reach is None:
            incomplete.update(issues)
            continue
        if not reach:
            continue
        found = checkout(folder)
        for slug in _checkout_lanes(found, issues, dict(evidence), incomplete):
            if found is not None and found.branch is not None:
                named.setdefault(slug, found.branch)
    return named


# A board row keeps a prompt cut at this many characters, with no mark where it was cut.
_PROMPT_CAP: Final = min(records.LAST_PROMPT_CAP_CHARS, records.INSTRUCTION_CAP_CHARS)


def _prompt_reasons(
    prompts: Sequence[str], issues: dict[str, model.IssueRef], joinable: set[str]
) -> dict[str, str]:
    """The lanes whose issue a prompt named, each with the prompt that named it.

    A typed issue link joins as a branch would (owner ruling, 2026-12-07), ended or not: what the
    person typed stays true of the session after it ends. So does a link in the message another
    local session started this one with, which is its first prompt (#1354); the reason says the
    session's prompt named the issue and never that the reader typed it.
    """
    reasons: dict[str, str] = {}
    for label, text in zip(("first", "latest"), prompts, strict=False):
        for slug in session_join.prompt_lanes((text,), issues, clip=_PROMPT_CAP) & joinable:
            reasons.setdefault(slug, f"Its {label} prompt names this issue.")
    return reasons


def _lane_sessions(  # noqa: C901, PLR0912 - the join keeps the order and the absence proof together
    lanes: tuple[model.Lane, ...],
    published: PlanSessions | None,
    ancestry: Callable[[str], frozenset[tuple[int, int]] | None],
    checkout: _Checkout | None = None,
) -> dict[str, _Join]:
    """Each lane's session keys and any reason the list is empty or incomplete.

    Folder first: a session below exactly one lane folder joins that lane, and below two joins
    none, with no branch fallback. Otherwise a session that has not ended may join the one
    tracker lane its checkout's branch names (owner ruling, 2026-12-01): a shared checkout's
    branch says nothing about what an ended session worked on. An empty list is published only
    when the lane could have been matched and every session was placed (AGENTS.md "Measured
    Invariants"), so a lane whose folder was refused, or that a session named alongside another
    lane, cannot say none was found. A session that may sit in several lanes leaves their
    known matches in place with `cannot-match`. `not-checked` is only a cold snapshot.
    """
    folders: dict[tuple[int, int], list[str]] = defaultdict(list)
    for lane in lanes:
        if lane.folder is not None:
            folders[lane.folder.device, lane.folder.inode].append(lane.slug)
    folder_reasons = _folder_reasons(lanes)
    issues = {lane.slug: lane.issue for lane in lanes if lane.issue is not None}
    with_folder = {slug for slugs in folders.values() for slug in slugs}
    joinable = with_folder | (issues.keys() if checkout is not None else set())
    joins: dict[str, _Join] = {lane.slug: _NO_JOIN for lane in lanes if lane.slug not in joinable}
    unchecked: dict[str, _Join] = dict.fromkeys(joinable, _Join(None, session_join.NOT_CHECKED))
    if published is None:
        return joins | unchecked

    matched: dict[str, list[_SessionReference]] = {slug: [] for slug in joinable}
    session_waits = {(harness, sid): label for harness, sid, label in published.waiting}
    lane_waits: dict[str, str] = {}
    # A folder settles its lanes once every session is examined. A branch settles a tracker
    # lane only when some checkout could have named it.
    evidence = {slug: slug in with_folder for slug in joinable}
    # A refused folder might hold a session Compass cannot see.
    # Sources that disagree on a lane's issue leave no branch to look for, and a session on that
    # issue's branch outside the folder is not the folder's to settle.
    unsure = {
        lane.slug
        for lane in lanes
        if lane.slug in joinable and (lane.folder_reason or lane.issue_conflict)
    }
    incomplete = set() if published.complete else set(joinable)
    prompted = {(harness, sid): texts for harness, sid, *texts in published.prompts}
    edits = {(harness, sid): folders for harness, sid, folders in published.edits}
    # An ended session whose folder the board did not record has no folder entry, but a link in
    # its prompts still joins it, so it is read with no folder.
    recorded = {(harness, sid) for harness, sid, _, _ in published.folders}
    unrecorded = tuple(
        (harness, sid, None, True) for harness, sid in prompted if (harness, sid) not in recorded
    )
    for harness, sid, cwd, ended in (*published.folders, *unrecorded) if joinable else ():
        key = _session_key(harness, sid)
        identities = ancestry(cwd) if key is not None and cwd is not None else frozenset()
        if identities is None:
            # A session with an unknown folder could sit below any lane folder, and a running
            # session's checkout could name any tracker lane. An ended one could still join the
            # lane its prompt links, below.
            incomplete.update(with_folder if ended else joinable)
        # A private or gone folder joins no lane, and its checkout is never read.
        named = {slug for identity in identities or () for slug in folders.get(identity, ())}
        branch = None
        by_branch: set[str] = set()
        if identities and cwd is not None and not named and issues and not ended:
            if checkout is None:
                # The session may name any tracker lane, including one with a folder.
                incomplete.update(issues)
            else:
                found = checkout(cwd)
                by_branch = _checkout_lanes(found, issues, evidence, incomplete)
                if found is not None and by_branch:
                    branch = found.branch
        edited = (
            _edited_lanes(
                edits.get((harness, sid), ()), issues, evidence, incomplete, ancestry, checkout
            )
            if not named and issues and not ended
            else {}
        )
        by_prompt = (
            _prompt_reasons(prompted.get((harness, sid), ()), issues, joinable) if not named else {}
        )
        if not named:
            named = by_branch | edited.keys() | by_prompt.keys()
        if len(named) > 1:
            # The session may be working on any of them.
            incomplete.update(named)
        elif named and key is not None:
            slug = named.pop()
            linked_by = _linked_by(
                branch if slug in by_branch else None,
                edited.get(slug),
                by_prompt.get(slug) or folder_reasons.get(slug),
            )
            matched[slug].append({"key": key, "linkedBy": linked_by} if linked_by else key)
            if not ended and (harness_label := session_waits.get((harness, sid))):
                lane_waits.setdefault(slug, harness_label)
    return joins | _settled(matched, lane_waits, evidence, unsure, incomplete)


def _steps(
    goal: model.Goal, published_ids: set[str], text: _TextProjection
) -> list[dict[str, Any]]:
    if not goal.steps or any(
        type(step.n) is not int or not 0 <= step.n <= _MAX_STEP_NUMBER for step in goal.steps
    ):
        return []
    numbers = {step.n for step in goal.steps}
    if numbers == {0} or len(numbers) != len(goal.steps):
        return []
    unplaced = set(goal.lanes)
    if not unplaced <= published_ids:
        return []
    # Incomplete or conflicting evidence leaves the entire goal flat.
    for step in goal.steps:
        for item in step.items:
            if item not in unplaced:
                return []
            unplaced.remove(item)
    if unplaced:
        return []
    return [
        {
            "n": step.n,
            "name": _display_label(step.name, text),
            "doneWhen": text(step.done_when),
            "items": list(step.items),
        }
        for step in goal.ordered_steps()
    ]


def _goals(
    goals: tuple[model.Goal, ...],
    published_lanes: list[dict[str, Any]],
    text: _TextProjection = _text,
) -> list[dict[str, Any]]:
    published_ids = {lane["id"] for lane in published_lanes}
    rows = []
    for goal in goals:
        lanes = list(dict.fromkeys(slug for slug in goal.lanes if slug in published_ids))
        steps = _steps(goal, published_ids, text)
        steps_reason = "no-steps" if goal.steps_measured and not goal.steps else "unverified"
        rows.append(
            {
                "id": text(goal.id),
                "title": _display_label(goal.title, text),
                "doneWhen": text(goal.done),
                "lanes": lanes,
                "steps": steps,
                **({"stepsReason": steps_reason} if not steps else {}),
                "proposal": "Proposed, not merged" if goal.origin.source.draft else None,
                "date": _date(goal.origin.date, text)
                if goal.origin.date and goal.origin.date.label in ("Due", "Target")
                else None,
                "additionalDates": [_date(date, text) for date in goal.origin.additional_dates],
                **({"itemCap": goal.item_cap} if goal.item_cap is not None else {}),
            }
        )
    return rows


type _Marked = Callable[[str], bool] | None


def _published_lanes(lanes: tuple[model.Lane, ...]) -> list[model.Lane]:
    # The one filter for every row that names a lane, so an ask can never point at a lane the
    # page did not receive.
    return [lane for lane in lanes if grammar.is_safe_lane_id(lane.slug)]


type _IssueCoordinate = tuple[str, str, str]


def _coordinate(issue: model.IssueRef) -> _IssueCoordinate:
    return issue.provider, issue.scope, issue.key.casefold()


def _waits_on(
    blockers: model.Blockers | None,
    items: dict[_IssueCoordinate, list[str]],
    published_ids: set[str],
    text: _TextProjection,
    marked: _Marked,
) -> dict[str, Any]:
    if blockers is None:
        return {}
    refs = []
    for blocker in blockers.entries:
        issue = blocker.issue
        matches = items.get(_coordinate(issue), [])
        if matches == [blocker.item_id]:
            refs.append(blocker.item_id)
            continue
        if matches or blocker.item_id in published_ids:
            return {}
        if issue.provider == "github" and not blocker.public_repository:
            return {}
        ref = f"{issue.scope}#{issue.key}" if issue.provider == "github" else issue.key
        if text(ref) != ref or (
            marked is not None and any(marked(name) for name in links.issue_address(issue).names)
        ):
            return {}
        refs.append(ref)
    result: dict[str, Any] = {"waitsOn": refs}
    if blockers.omitted:
        result["waitsOnOmitted"] = blockers.omitted
    return result


def _item_state(
    lane: model.Lane, joined: _Join, ask_reason: str | None
) -> tuple[str | None, str | None]:
    state = lane.state if lane.state in LANE_STATES else None
    if state == markdown.STATUS_UNKNOWN or (state is None and lane.tracker_item):
        return state, None
    if state in ("done", "dropped", "blocked"):
        return state, lane.state_reason if state != "done" else None
    if lane.blocked_labels is not None and lane.blocked_labels.matches:
        return "blocked", f"Labelled {min(lane.blocked_labels.matches)}."
    if state == "waiting" and lane.state_reason:
        return state, lane.state_reason
    if ask_reason is None and joined.waiting_harness is not None:
        ask_reason = f"{joined.waiting_harness} session is waiting on you."
    return ("waiting", ask_reason) if ask_reason is not None else (state, None)


def _lanes(
    lanes: tuple[model.Lane, ...],
    joins: dict[str, _Join],
    text: _TextProjection = _text,
    marked: _Marked = None,
    *,
    ask_reasons: dict[str, str] | None = None,
    hidden_issue_text: frozenset[str] = frozenset(),
) -> list[dict[str, Any]]:
    published = _published_lanes(lanes)
    items: dict[_IssueCoordinate, list[str]] = defaultdict(list)
    published_ids = {lane.slug for lane in published}
    for lane in published:
        if lane.issue is not None:
            items[_coordinate(lane.issue)].append(lane.slug)
    rows = []
    for lane in published:
        joined = joins.get(lane.slug, _NO_JOIN)
        state, reason = _item_state(
            lane,
            joined,
            ask_reasons.get(lane.slug) if ask_reasons and not lane.issue_conflict else None,
        )
        row = {
            "id": lane.slug,
            "title": _display_label(lane.goal, text) or lane.slug,
            "doneWhen": text(lane.done),
            "state": state,
            "date": _date(lane.date, text),
            "additionalDates": [_date(date, text) for date in lane.additional_dates],
            "sessions": joined.sessions,
            "sessionsReason": joined.absence,
            "link": links.published(links.issue_address(lane.issue), marked)
            if lane.issue is not None
            else None,
            **_waits_on(lane.blockers, items, published_ids, text, marked),
        }
        if reason and (sentence := _explanation(reason.removesuffix("."), text)):
            row["reason"] = _cap(f"{sentence}.", _TEXT_CHARS)
        if lane.issue_text is not None and lane.slug not in hidden_issue_text:
            row["summary"] = lane.issue_text.summary
            if lane.issue_text.checklist:
                row["checklist"] = [
                    {"text": line.text, "checked": line.checked}
                    for line in lane.issue_text.checklist
                ]
        rows.append(row)
    return rows


def _project(
    plan: model.PlanModel, joins: dict[str, _Join], marked: _Marked = None
) -> dict[str, Any]:
    lanes = _lanes(plan.lanes, joins, marked=marked)
    lane_titles = {row["id"]: row["title"] for row in lanes}
    return {
        "state": "ready",
        "goals": _goals(plan.goals, lanes),
        "lanes": lanes,
        "asks": [
            {
                "id": _text(ask.id),
                "text": _text(ask.text),
                "at": _text(ask.timestamp),
                "timeLabel": ask.date.label if ask.date is not None else None,
                "source": _text(ask.source),
                "lane": {"id": ask.lane, "title": lane_titles[ask.lane]}
                if ask.lane is not None and ask.lane in lane_titles
                else None,
            }
            for ask in plan.asks
        ],
        "trackerAsks": None,
        "trackerAsksEnabled": False,
        "trackerAsksFreshForMs": None,
        "design": [
            {
                "title": _text(decision.title),
                "summary": None,
                "decided": decision.decided,
                "source": _text(decision.origin.source.label),
                "date": _date(decision.origin.date),
            }
            for decision in plan.decisions
        ],
        "tracker": [_item(item) for item in plan.tracker],
        "inventory": [_item(item) for item in plan.inventory],
        "diagrams": [_diagram(diagram) for diagram in plan.diagrams],
        "sources": [_source(source) for source in plan.sources],
        "logRejected": plan.log_rejected,
        "trackerRead": None,
        "limits": LIMITS,
    }


def _issue_revision(lane: model.Lane) -> tuple[datetime, str]:
    if lane.date is None or lane.date.label != "Updated" or lane.date.value is None:
        return datetime.min.replace(tzinfo=UTC), ""
    stamp = lane.date.value
    # datetime parses microseconds, while the tracker admits up to nine fractional digits.
    zone_width = 1 if stamp.endswith("Z") else 6
    fraction = stamp[:-zone_width].partition(".")[2]
    return datetime.fromisoformat(stamp), fraction.ljust(9, "0")[6:]


def _latest_issue_copies(copies: list[model.Lane]) -> list[model.Lane]:
    revisions = [_issue_revision(lane) for lane in copies]
    newest = max(revisions)
    return [lane for lane, revision in zip(copies, revisions, strict=True) if revision == newest]


def _issue_dates(
    latest: list[model.Lane],
) -> tuple[model.ItemDate | None, tuple[model.ItemDate, ...]]:
    first = latest[0]
    # A newer revision can clear a date. For equal revisions keep only dates every copy agrees on.
    dates = tuple(
        date
        for date in first.additional_dates
        if all(date in lane.additional_dates for lane in latest[1:])
    )
    primary = min(
        (lane.date for lane in latest if lane.date is not None),
        key=lambda date: date.value or "",
        default=None,
    )
    return primary, dates


def _agreed_blocked_labels(copies: list[model.Lane]) -> model.BlockedLabels | None:
    measured = [copy.blocked_labels.matches for copy in copies if copy.blocked_labels is not None]
    if not measured:
        return None
    first, *rest = measured
    if first is None or any(matches is None for matches in rest):
        return model.BlockedLabels(None)
    return model.BlockedLabels(
        first.intersection(*(matches for matches in rest if matches is not None))
    )


def _merge_tracker_rows(
    local: model.PlanModel,
    data: Iterable[model.TrackerData],
    lane_folders: dict[str, str],
    lane_folder: Callable[[str], tuple[model.FolderIdentity | None, str | None]],
    *,
    current_copies: dict[str, list[tuple[int, model.Lane]]] | None = None,
) -> model.PlanModel:
    goals = list(local.goals)
    lanes = {lane.slug: lane for lane in local.lanes}
    sources = list(local.sources)
    explicit: dict[str, set[str | None]] = {
        slug: {state} for slug, state in local.file_lane_states.items()
    }
    ordinary: dict[str, set[str | None]] = defaultdict(set)
    explicit_reasons: dict[str, set[str | None]] = {
        slug: {model.file_state_reason(state)} for slug, state in local.file_lane_states.items()
    }
    ordinary_reasons: dict[str, set[str | None]] = defaultdict(set)
    remote: dict[str, list[model.Lane]] = defaultdict(list)
    for read in data:
        goals.extend(read.goals)
        for lane in read.lanes:
            remote[lane.slug].append(lane)
            current = lanes.setdefault(lane.slug, lane)
            lanes[lane.slug] = replace(
                current,
                serves=tuple(dict.fromkeys((*current.serves, *lane.serves))),
            )
            if lane.slug in read.project_status_lanes:
                explicit.setdefault(lane.slug, set()).add(lane.state)
                explicit_reasons.setdefault(lane.slug, set()).add(lane.state_reason)
            else:
                ordinary[lane.slug].add(lane.state)
                ordinary_reasons[lane.slug].add(lane.state_reason)

    local_lanes = {lane.slug: lane for lane in local.lanes}
    for slug in sorted(remote):
        lane = lanes[slug]
        latest = _latest_issue_copies(remote[slug])
        primary, dates = _issue_dates(latest)
        local_lane = local_lanes.get(slug)
        if local_lane is not None:
            primary = local_lane.date or primary
            local_labels = {date.label for date in local_lane.additional_dates}
            dates = (
                *local_lane.additional_dates,
                *(date for date in dates if date.label not in local_labels),
            )
        states = explicit.get(slug) or ordinary[slug]
        reasons = explicit_reasons.get(slug, ordinary_reasons[slug])
        copies = [copy.issue for copy in remote[slug]]
        merged = _merged_issue(copies)
        # An incomplete copy of the current revision cannot corroborate an older measurement.
        blockers = {copy.blockers for copy in latest}
        issue_text = {copy.issue_text for copy in latest if copy.issue_text is not None}
        label_copies = (
            [copy for _, copy in current_copies.get(slug, ())]
            if current_copies is not None
            else latest
        )
        labels = (
            _agreed_blocked_labels(label_copies)
            if merged is not None
            and all(
                copy.issue is not None and _coordinate(copy.issue) == _coordinate(merged)
                for copy in label_copies
            )
            else None
        )
        lane = replace(
            lane,
            issue=merged,
            tracker_item=True,
            issue_conflict=merged is None and any(copies),
            blockers=next(iter(blockers)) if len(blockers) == 1 and merged is not None else None,
            blocked_labels=labels,
            issue_text=next(iter(issue_text))
            if len(issue_text) == 1 and merged is not None
            else None,
        )
        folder = lane_folders.get(slug)
        if folder is not None and lane.folder is None and lane.folder_reason is None:
            identity, reason = lane_folder(folder)
            lane = replace(lane, folder=identity, folder_reason=reason, tracker_folder=True)
            if reason is not None:
                sources.append(model.Source("lane folder", slug, "", reason=reason))
        lanes[slug] = replace(
            lane,
            date=primary,
            additional_dates=dates,
            state=next(iter(states)) if len(states) == 1 else None,
            state_reason=next(iter(reasons)) if len(states) == len(reasons) == 1 else None,
        )

    # Both row types carry membership. Preserve local rows with duplicate goal IDs, which
    # deliberately have their own lane lists, and add any new edges explicitly named by lanes.
    members: dict[str, list[str]] = defaultdict(list)
    for lane in lanes.values():
        for goal_id in lane.serves:
            members[goal_id].append(lane.slug)
    goals = [
        replace(goal, lanes=tuple(dict.fromkeys((*goal.lanes, *members[goal.id]))))
        for goal in goals
    ]
    return replace(local, goals=tuple(goals), lanes=tuple(lanes.values()), sources=tuple(sources))


def _merged_issue(copies: list[model.IssueRef | None]) -> model.IssueRef | None:
    """The issue every source's copy of a lane names, or None when they disagree.

    Copies that disagree on the issue link nowhere and match no branch. Copies of one issue
    keep each source's repositories: a source with no list allows any repository, so the
    merged list is None, and otherwise it is every listed repository.
    """
    identities = {(copy.provider, copy.scope, copy.key) if copy else None for copy in copies}
    first = copies[0]
    if len(identities) != 1 or first is None:
        return None
    repositories = [copy.branch_repos for copy in copies if copy is not None]
    if None in repositories:
        return replace(first, branch_repos=None)
    return replace(
        first, branch_repos=tuple(sorted({repo for repos in repositories for repo in repos or ()}))
    )


@dataclass(frozen=True)
class _FreshTrackerRead:
    data: model.TrackerData
    observed_at: float
    fresh_for_ms: int


def _freshest_goals(reads: dict[int, _FreshTrackerRead]) -> dict[str, model.TrackerData]:
    by_goal: dict[str, _FreshTrackerRead] = {}
    conditions: dict[str, str] = {}
    for read in reads.values():
        (goal,) = read.data.goals
        previous = by_goal.get(goal.id)
        if previous is None or read.observed_at > previous.observed_at:
            by_goal[goal.id] = read
        # Reads are in settings order. A refresh changes membership without reordering
        # the reader's completion sentences.
        if goal.done is not None:
            conditions.setdefault(goal.id, goal.done)
    # An alias can report an empty goal. Its older membership must not enter the merge.
    return {
        goal_id: replace(read.data, goals=(replace(read.data.goals[0], done=conditions[goal_id]),))
        if goal_id in conditions
        else read.data
        for goal_id, read in by_goal.items()
    }


def _tracker_projection(
    observations: tuple[Observation, ...], settings: settings.Settings, refresh: TrackerRefresh
) -> tuple[list[dict[str, Any]], dict[int, _FreshTrackerRead], int | None]:
    marked = settings.sources.policy.marked_name
    kinds = Counter((source.provider, source.kind) for source in settings.trackers)
    positions: Counter[tuple[str, str]] = Counter()
    sources = []
    data = {}
    ask_lifetimes = []
    remaining = refresh.remaining_ms(observations)
    for index, (declaration, observation) in enumerate(
        zip(settings.trackers, observations, strict=True)
    ):
        kind = declaration.kind
        provider = declaration.provider
        group = (provider, kind)
        positions[group] += 1
        lifetime = remaining[index]
        reason: str | None = observation.reason or tracker_cli.Reason.CLI_FAILED
        if observation.data is not None and observation.observed_at is not None and lifetime:
            data[index] = _FreshTrackerRead(observation.data, observation.observed_at, lifetime)
            if declaration.ask_labels:
                ask_lifetimes.append(lifetime)
            status = "ok" if observation.data.lanes else "empty"
            reason = None
        elif observation.data is not None:
            status, reason = "expired", "expired"
        elif observation.retrying and observation.reason not in (
            None,
            tracker_cli.Reason.REFRESHING,
        ):
            status = "retrying"
        else:
            status = "refreshing" if reason == tracker_cli.Reason.REFRESHING else "refused"
        labels = (
            tracker_source.GITHUB_SOURCE_LABELS
            if provider == "github"
            else tracker_source.LINEAR_SOURCE_LABELS
        )
        cap = data[index].data.goals[0].item_cap if index in data else None
        sources.append(
            {
                "label": labels[kind],
                **({"itemCap": cap} if cap is not None else {}),
                "kind": f"{provider} {kind}",
                "fileLabel": None,
                "position": positions[group] if kinds[group] > 1 else None,
                "state": status,
                "reason": reason,
                # Only a completed read proved the page exists, and which form a project's takes.
                "link": links.published(observation.data.source_address, marked)
                if observation.data is not None
                else None,
            }
        )
    return sources, data, min(ask_lifetimes, default=None)


def _row_changes(before: list[dict[str, Any]], after: list[dict[str, Any]]) -> dict[str, Any]:
    previous: dict[str, list[dict[str, Any]]] = defaultdict(list)
    current: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in before:
        previous[row["id"]].append(row)
    for row in after:
        current[row["id"]].append(row)
    return {
        "remove": [key for key in previous if key not in current],
        "upsert": [row for row in after if current[row["id"]] != previous.get(row["id"])],
    }


def _expired_sources(sources: list[dict[str, Any]], expired: set[int]) -> list[dict[str, Any]]:
    rows = []
    for index, source in enumerate(sources):
        if index not in expired:
            rows.append(source)
            continue
        expired_source = {**source, "state": "expired", "reason": "expired"}
        expired_source.pop("itemCap", None)
        rows.append(expired_source)
    return rows


def _tracker_updates(
    reads: dict[int, _FreshTrackerRead],
    render: Callable[
        [dict[int, _FreshTrackerRead]],
        tuple[model.PlanModel, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]],
    ],
    goals: list[dict[str, Any]],
    lanes: list[dict[str, Any]],
    local_sources: list[dict[str, Any]],
    tracker_sources: list[dict[str, Any]],
) -> list[tuple[float, dict[str, Any]]]:
    deadlines = sorted({read.observed_at for read in reads.values()})
    updates = []
    for at, next_at in pairwise(deadlines):
        expired = {index for index, read in reads.items() if read.observed_at <= at}
        _, next_goals, next_lanes, folder_sources = render(
            {index: read for index, read in reads.items() if index not in expired}
        )
        updates.append(
            (
                next_at,
                {
                    "goals": _row_changes(goals, next_goals),
                    "lanes": _row_changes(lanes, next_lanes),
                    "sources": [
                        *local_sources,
                        *_expired_sources(tracker_sources, expired),
                        *folder_sources,
                    ],
                },
            )
        )
        goals, lanes = next_goals, next_lanes
    return updates


def _ask_revision(lane: model.Lane, source_label: str) -> tuple[datetime, str, str, str]:
    return (*_issue_revision(lane), lane.goal or "", source_label)


type _AskCandidate = tuple[model.TrackerAskIssue, tuple[str, ...], tuple[str, ...], str]
type _AskKind = Literal["decision", "review"]


def _confirmed_ask_reason(
    evidence: list[tuple[str, model.TrackerAskIssue | None, tuple[str, ...]]],
) -> str | None:
    if len({viewer for viewer, _, _ in evidence}) != 1:
        return None
    known = [issue for _, issue, _ in evidence if issue is not None]
    if len(known) != len(evidence):
        return None
    matching_rules = [
        rule for _, _, rule in evidence if all(issue.matches(rule) for issue in known)
    ]
    if not matching_rules:
        return None
    common = set.intersection(*(set(issue.labels) for issue in known))
    label = min(
        (label for rule in matching_rules for label in rule if label in common), default=None
    )
    if label is not None:
        return f"Labelled {label} and assigned to you."
    return "An open tracker ask is assigned to you."


def _current_item_copies(
    reads: dict[int, _FreshTrackerRead],
    freshest: dict[str, model.TrackerData],
) -> dict[str, list[tuple[int, model.Lane]]]:
    # An older alias cannot add membership to a goal, but it can contradict
    # another observation of an item at the same current tracker revision.
    by_goal = {goal: {lane.slug: lane for lane in data.lanes} for goal, data in freshest.items()}
    revisions: dict[str, tuple[datetime, str]] = {}
    for lanes in by_goal.values():
        for slug, lane in lanes.items():
            revision = _issue_revision(lane)
            revisions[slug] = max(revision, revisions.get(slug, revision))
    copies: dict[str, list[tuple[int, model.Lane]]] = defaultdict(list)
    for index, fresh in reads.items():
        (goal,) = fresh.data.goals
        for lane in fresh.data.lanes:
            if lane.slug in by_goal[goal.id] and _issue_revision(lane) == revisions[lane.slug]:
                copies[lane.slug].append((index, lane))
    return copies


def _item_ask_reasons(
    declarations: tuple[Declaration, ...],
    reads: dict[int, _FreshTrackerRead],
    freshest: dict[str, model.TrackerData],
    copies: dict[str, list[tuple[int, model.Lane]]],
) -> dict[str, str]:
    # A newer issue revision can displace an earlier ask even when its
    # declaration did not opt into asks. Unrelated unread asks do not vote.
    measured: dict[int, tuple[str, dict[str, model.TrackerAskIssue]]] = {}
    for index, fresh in reads.items():
        if not declarations[index].ask_labels:
            continue
        (goal,) = fresh.data.goals
        read = fresh.data.ask_read
        current = freshest[goal.id].ask_read
        if read is not None and current is not None and read.viewer == current.viewer:
            measured[index] = read.viewer, {issue.lane.slug: issue for issue in read.issues}
    reasons = {}
    for slug, lanes in copies.items():
        identities = {_coordinate(lane.issue) if lane.issue else None for _, lane in lanes}
        if len(identities) != 1:
            continue
        evidence = [
            (viewer, issues.get(slug), declarations[index].ask_labels)
            for index, _ in lanes
            if declarations[index].ask_labels
            for viewer, issues in (measured.get(index, ("", {})),)
        ]
        if reason := _confirmed_ask_reason(evidence):
            reasons[slug] = reason
    return reasons


def _tracker_asks(
    declarations: tuple[Declaration, ...],
    reads: dict[int, _FreshTrackerRead],
    sources: list[dict[str, Any]],
    lanes: tuple[model.Lane, ...],
    marked: _Marked = None,
) -> list[dict[str, Any]] | None:
    freshest = _freshest_goals(reads)
    copies: dict[str, list[model.TrackerAskIssue]] = defaultdict(list)
    candidates: dict[str, list[_AskCandidate]] = defaultdict(list)
    account = None
    for index, declaration in enumerate(declarations):
        if not declaration.ask_labels:
            continue
        fresh = reads.get(index)
        if fresh is None or (read := fresh.data.ask_read) is None:
            return None
        (goal,) = fresh.data.goals
        current = freshest[goal.id].ask_read
        if current is None or current.viewer != read.viewer:
            return None
        if account is not None and account != (declaration.provider, read.viewer):
            return None
        account = declaration.provider, read.viewer
        for issue in read.issues:
            copies[issue.lane.slug].append(issue)
        source_label = sources[index]["label"]
        for issue in current.issues:
            candidates[issue.lane.slug].append(
                (issue, declaration.ask_labels, declaration.review_labels, source_label)
            )

    link_host = "linear.app" if account is not None and account[0] == "linear" else "github.com"
    current_revisions = {
        slug: _issue_revision(observations[0][1])
        for slug, observations in _current_item_copies(reads, freshest).items()
    }
    return _publish_tracker_asks(
        candidates, copies, lanes, link_host, marked, current_revisions=current_revisions
    )


def _publish_tracker_asks(
    candidates: dict[str, list[_AskCandidate]],
    copies: dict[str, list[model.TrackerAskIssue]],
    lanes: tuple[model.Lane, ...],
    link_host: str,
    marked: _Marked = None,
    *,
    current_revisions: dict[str, tuple[datetime, str]],
) -> list[dict[str, Any]] | None:
    asks: dict[str, tuple[model.Lane, str, _AskKind]] = {}
    for slug, rules in candidates.items():
        if not grammar.is_safe_lane_id(slug):
            continue
        revision = current_revisions.get(slug)
        evidence = [
            issue
            for issue in copies[slug]
            if revision is None or _issue_revision(issue.lane) == revision
        ]
        # An issue read without asks can supersede every measured copy. Its older ask
        # then has no current evidence, while the other issues can still be measured.
        if not evidence:
            continue
        qualifying: list[tuple[model.Lane, str, _AskKind]] = []
        for issue, rule, reviews, source_label in rules:
            # An older source can still configure a rule. Use current labels and
            # assignment to answer it, and prefer a matching current source for display.
            answer = (
                evidence[0]
                if revision is not None and _issue_revision(issue.lane) != revision
                else issue
            )
            matches = answer.matches(rule)
            review = answer.matches(reviews)
            # Only current membership supplies candidates. Enabled observations can still
            # contradict a match, even when an alias no longer supplies the goal's lanes.
            if any(
                other.matches(rule) != matches or other.matches(reviews) != review
                for other in evidence
            ):
                return None
            if matches:
                qualifying.append((issue.lane, source_label, "review" if review else "decision"))
        if qualifying:
            newest_lane, source_label, _ = max(
                qualifying, key=lambda row: _ask_revision(row[0], row[1])
            )
            kind: _AskKind = (
                "review" if any(row[2] == "review" for row in qualifying) else "decision"
            )
            if revision is not None and _issue_revision(newest_lane) != revision:
                newest_lane = max(
                    (issue.lane for issue in evidence), key=lambda lane: lane.goal or ""
                )
            asks[slug] = newest_lane, source_label, kind
    return _tracker_ask_rows(asks, lanes, link_host, marked)


def _tracker_ask_rows(
    asks: dict[str, tuple[model.Lane, str, _AskKind]],
    lanes: tuple[model.Lane, ...],
    link_host: str,
    marked: _Marked,
) -> list[dict[str, Any]]:
    lane_by_id = {lane.slug: lane for lane in _published_lanes(lanes)}
    # Preserve map order for attached asks and include measured asks without a published item.
    published = []
    for slug in dict.fromkeys((*lane_by_id, *asks)):
        if (ask := asks.get(slug)) is None:
            continue
        issue_lane, source_label, kind = ask
        lane = lane_by_id.get(slug)
        issue_ref = lane.issue if lane is not None else issue_lane.issue
        row = {
            "title": _text(issue_lane.goal),
            "linkHost": link_host,
            "source": _text(source_label),
            "kind": kind,
            "lane": lane.slug if lane is not None else "",
            "goals": [_text(goal_id) for goal_id in lane.serves] if lane is not None else [],
            "link": links.published(links.issue_address(issue_ref), marked)
            if issue_ref is not None
            else None,
        }
        if lane is not None:
            row["itemId"] = lane.slug
        published.append(row)
    return published


def payload(
    config: RuntimeConfig,
    state: RuntimeState,
    *,
    clock: Callable[[], float] = time.time,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    trackers = state.plan_trackers
    with trackers.settings_lock:
        loaded = settings.load(
            config.state_home, enabled=config.plan_enabled, git_enabled=config.git_probe_enabled
        )
        if loaded.settings is None:
            trackers.observe("", (), enabled=False)
            if loaded.reason == settings.NOT_CONFIGURED:
                return {"state": "not-configured"}
            return {"state": "refused", "reason": loaded.reason}

        observations = trackers.observe(
            loaded.settings.digest,
            loaded.settings.trackers,
            enabled=config.plan_trackers_enabled,
        )
    timeout = config.git_probe_timeout_sec
    plan = readers.read_plan(
        loaded.settings,
        git_timeout_sec=timeout,
        state=state,
        git_deadline=time.monotonic() + timeout,
    ).model
    policy = loaded.settings.sources.policy
    published = state.snapshot.plan_sessions(
        config.window_hours, now=clock(), max_age=config.collect_memo_sec, monotonic_now=monotonic()
    )
    ancestry = cache(lambda cwd: io.plan_session_ancestry(cwd, policy))
    # Read once per folder per reply, and only for a folder whose ancestry was admitted.
    # `--no-git` leaves unmatched live sessions with no branch evidence.
    checkout = (
        cache(lambda cwd: io.plan_session_checkout(cwd, policy))
        if config.git_probe_enabled
        else None
    )
    projected = _project(plan, _lane_sessions(plan.lanes, published, ancestry), policy.marked_name)
    if not loaded.settings.summary_enabled:
        # A file left from before the summary was turned off would describe a tracker no board
        # has read since; withdraw it so turning the summary on again starts unmeasured.
        summary_states.forget(config.state_home)
    elif config.git_probe_enabled:
        # Saved for the SessionStart summary, which cannot read the tracker itself. Without Git
        # the board read no tracker, so it keeps the last file rather than saving nothing over
        # it. A saved summary uses file evidence because a session wait can end between reads.
        # A failed write leaves that file to age out; the board's reply does not depend on it.
        with contextlib.suppress(OSError, ValueError):
            summary_states.save(
                config.state_home,
                {
                    **projected,
                    "lanes": [
                        {"id": row["id"], "state": plan.file_lane_states.get(row["id"])}
                        for row in projected["lanes"]
                    ],
                },
                now=time.time(),
                settings=loaded.settings.digest,
            )
    projected["unreadSessionStores"] = list(published.unread_stores) if published else []
    return _with_tracker_reads(
        projected, plan, loaded.settings, observations, trackers, published, ancestry, checkout
    )


def _with_tracker_reads(
    projected: dict[str, Any],
    plan: model.PlanModel,
    settings: settings.Settings,
    observations: tuple[Observation, ...],
    trackers: TrackerRefresh,
    published: PlanSessions | None,
    ancestry: Callable[[str], frozenset[tuple[int, int]] | None],
    checkout: _Checkout | None,
) -> dict[str, Any]:
    admitted_folder = cache(settings.sources.lane_folder)
    marked = settings.sources.policy.marked_name
    # Shared text passes through the same redaction at every deadline in this reply.
    text = cache(_text)
    lane_folders = settings.tracker_lane_folders()

    def render(
        reads: dict[int, _FreshTrackerRead],
    ) -> tuple[model.PlanModel, list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        freshest = _freshest_goals(reads)
        copies = _current_item_copies(reads, freshest)
        merged = _merge_tracker_rows(
            plan, freshest.values(), lane_folders, admitted_folder, current_copies=copies
        )
        joins = _lane_sessions(merged.lanes, published, ancestry, checkout)
        reasons = _item_ask_reasons(settings.trackers, reads, freshest, copies)
        lanes = _lanes(
            merged.lanes,
            joins,
            text,
            marked,
            ask_reasons=reasons,
            hidden_issue_text=hidden_issue_text,
        )
        return (
            merged,
            _goals(merged.goals, lanes, text),
            lanes,
            [_source(source) for source in merged.sources[len(plan.sources) :]],
        )

    asks_enabled = any(source.ask_labels for source in settings.trackers)
    projected["trackerAsksEnabled"] = asks_enabled
    tracker_sources, reads, _ = _tracker_projection(observations, settings, trackers)
    local_sources = projected["sources"]
    while reads:
        freshest = _freshest_goals(reads)
        # Expiry updates travel in this reply, before the disabled source expires.
        hidden_issue_text = frozenset(
            lane.slug
            for index, fresh in reads.items()
            if not settings.trackers[index].issue_text
            for lane in freshest[fresh.data.goals[0].id].lanes
        )
        merged, goals, lanes, folder_sources = render(reads)
        updates = _tracker_updates(reads, render, goals, lanes, local_sources, tracker_sources)
        # Folder admission and the session join can finish after a read's deadline.
        # Rebuild without reads that expired while projecting the board.
        next_sources, still_fresh, next_ask_lifetime = _tracker_projection(
            observations, settings, trackers
        )
        if still_fresh.keys() == reads.keys():
            deadlines = {read.observed_at: read.fresh_for_ms for read in still_fresh.values()}
            projected.update(
                goals=goals,
                lanes=lanes,
                sources=[*local_sources, *tracker_sources, *folder_sources],
                trackerRead={
                    "freshForMs": min(deadlines.values()),
                    "localGoals": projected["goals"],
                    "localLanes": projected["lanes"],
                    "localSources": [
                        *local_sources,
                        *_expired_sources(tracker_sources, set(reads)),
                    ],
                    "updates": [
                        {"freshForMs": deadlines[observed_at], **update}
                        for observed_at, update in updates
                    ],
                },
            )
            if asks_enabled:
                asks = _tracker_asks(
                    settings.trackers, still_fresh, tracker_sources, merged.lanes, marked
                )
                if asks is not None:
                    projected.update(trackerAsks=asks, trackerAsksFreshForMs=next_ask_lifetime)
            return projected
        tracker_sources, reads = next_sources, still_fresh
    local_sources.extend(tracker_sources)
    return projected


_SUMMARY_BYTES: Final = 1500
_SUMMARY_ASKS: Final = 3
# Each text line is cut to its own byte cap, so every field fits and none is dropped for size:
# 2 * 320 + 3 * 240 for the text, at most 37 for progress (4,096 lanes, the saved-state cap),
# 33 for the widest lane state, 30 for the omitted-ask count and 7 newlines is 1,467 bytes.
_BRIEF_LINE_BYTES: Final = 320
_ASK_LINE_BYTES: Final = 240
# The summary's plain words for each published lane state: a closed table, so no published text
# is echoed as a state. Planned, In progress, Blocked and Done are the Plan page's words; Waiting
# and Dropped are chosen here because the page has no lane word for them.
_STATE_WORDS: Final = MappingProxyType(
    {
        "not_started": "Planned",
        "running": "In progress",
        "waiting": "Waiting",
        "blocked": "Blocked",
        "done": "Done",
        "dropped": "Dropped",
        markdown.STATUS_UNKNOWN: markdown.STATUS_UNKNOWN,
    }
)
# Dropped and unrecognised states are shown but never counted: neither says how far the goal is.
_COUNTED_STATES: Final = frozenset(settings.BOARD_GROUPS) - {"dropped"}
_UNMEASURED: Final = "not measured"


def _fit(label: str, value: str | None, limit: int) -> str | None:
    """`label: value` within `limit` UTF-8 bytes, cut at a character with a redaction marker
    kept whole; None for an empty value or one that is not a single line."""
    if not value or not grammar.is_line(value):
        return None
    line = f"{label}: {value}"
    if len(line.encode("utf-8")) <= limit:
        return line
    room = limit - len(records.CUT_MARK.encode("utf-8"))
    cut = len(line.encode("utf-8")[:room].decode("utf-8", "ignore"))
    marker = records.SECRET_MARKER
    start = line.find(marker, max(0, cut - len(marker) + 1), cut + len(marker) - 1)
    return line[: start if start != -1 else cut] + records.CUT_MARK


def _progress(slug: str, snapshot: summary_states.Snapshot | None) -> str:
    """Done lanes among the measured lanes serving the lane's one goal, worded as the Plan page
    words it. With no lane measured there is no count, so it never reads "0 of 0"."""
    if snapshot is None:
        return _UNMEASURED
    serving = [goal for goal in snapshot.goals if slug in goal]
    if len(serving) != 1:
        return _UNMEASURED
    measured = [
        state
        for lane in serving[0]
        if (state := snapshot.states.get(lane)) is not None and state in _COUNTED_STATES
    ]
    if not measured:
        return _UNMEASURED
    done = measured.count("done")
    unit = "lane is" if len(measured) == 1 else "lanes are"
    return f"{done} of {len(measured)} {unit} done"


def _summary(
    lane: dict[str, Any], asks: list[str | None], snapshot: summary_states.Snapshot | None
) -> str:
    slug = lane["id"]
    state = snapshot.states.get(slug) if snapshot is not None else None
    shown = [line for text in asks if (line := _fit("Ask", text, _ASK_LINE_BYTES)) is not None][
        :_SUMMARY_ASKS
    ]
    lines = [
        line
        for label, value in (("Goal", lane["title"]), ("Done when", lane["doneWhen"]))
        if (line := _fit(label, value, _BRIEF_LINE_BYTES)) is not None
    ]
    lines.append(f"Progress: {_progress(slug, snapshot)}")
    lines.append(f"Lane state: {_STATE_WORDS.get(state, _UNMEASURED) if state else _UNMEASURED}")
    lines.extend(shown)
    if remaining := len(asks) - len(shown):
        lines.append(f"More open asks: {remaining}")
    # At most two brief lines, two status lines, three asks and one count: below the line cap.
    return "\n".join(lines)


def _summary_lane(config: settings.Settings, cwd: str) -> model.Lane | None:
    """The one lane whose declared folder holds `cwd`, among lanes the board would publish.

    The board matches against lanes whose brief it read. Here a declared folder is checked under
    the privacy rules, and its brief read, only when a plain stat puts it in `cwd`'s admitted
    ancestry: the same answer, without walking 200 folders inside the hook's time limit.
    """
    brief = config.briefs
    if brief is None:
        return None
    ancestry = io.plan_session_ancestry(cwd, config.sources.policy)
    if not ancestry:
        return None
    matches: list[model.Lane] = []
    for slug, folder in brief.lane_folders.items():
        try:
            info = os.stat(folder)
        except OSError:
            continue
        identity = (info.st_dev, info.st_ino)
        if identity not in ancestry:
            continue
        matches.extend(
            lane
            for lane in readers.lane_briefs(config, slug)
            if lane.folder is not None and (lane.folder.device, lane.folder.inode) == identity
        )
    return matches[0] if len(matches) == 1 else None


def _states_admitted(config: settings.Settings) -> bool:
    """Whether the settings still admit every tracker and goals file the saved states came from.

    The check is the board's own, by metadata and with no Git: a repository that has since gone
    or become private measures nothing, whatever the file says.
    """
    return all(
        config.sources.declared_tree_source(repo, kind, path).reason is None
        for repo in config.sources.repositories
        for kind, path in repo.files
        if kind in {"tracker", "goals"}
    )


def session_summary(
    home: str, *, lane: str | None, cwd: str | None = None, now: float | None = None
) -> str:
    try:
        if lane is not None and not grammar.is_safe_lane_id(lane):
            return ""
        # The settings are admitted as a board with Git on admits them; that check runs no Git.
        # The summary then reads only the lane's brief and the log, never a repository, so the
        # hook starts no program. Lane state and progress come from what the board last saved
        # (`summary_states`).
        loaded = settings.load(home).settings
        if loaded is None or not loaded.summary_enabled:
            return ""
        if lane is not None:
            briefs = readers.lane_briefs(loaded, lane)
            brief = briefs[0] if len(briefs) == 1 else None
        else:
            brief = _summary_lane(loaded, os.getcwd() if cwd is None else cwd)
        if brief is None:
            return ""
        # Only this lane's fields are projected, through the board's own text filter.
        row = {
            "id": brief.slug,
            "title": _display_label(brief.goal) or brief.slug,
            "doneWhen": _text(brief.done),
        }
        asks = [_text(ask.text) for ask in readers.lane_asks(loaded, brief.slug)]
        snapshot = (
            summary_states.load(
                home, now=time.time() if now is None else now, settings=loaded.digest
            )
            if _states_admitted(loaded)
            else None
        )
        return _summary(row, asks, snapshot)
    except Exception:  # noqa: BLE001 - SessionStart must abstain even on an unexpected reader error.
        return ""
