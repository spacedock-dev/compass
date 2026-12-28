"""Read Linear project and milestone membership through the installed Linear CLI."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import replace
from datetime import date
from itertools import batched
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from compass_runtime import link_hosts
from compass_runtime.redaction import rows as redaction_rows

from . import grammar, links, markdown, model, tracker_source, tracker_statuses
from .tracker_cli import (
    ISSUE_TEXT_BATCH_SIZE,
    LINEAR_ISSUE_TEXT_QUERY,
    LINEAR_MILESTONE_LIMIT,
    LINEAR_MILESTONE_QUERY,
    LINEAR_VIEWER_QUERY,
    Reason,
    TrackerError,
)

if TYPE_CHECKING:
    from .tracker_cli import TrackerCLI

# Request one witness beyond the display limit so a full list of 200 can be measured.
_ROW_LIMIT = 200
# The CLI flattens the default label page without reporting whether another page exists.
_LABEL_PAGE_SIZE = 50
# The pinned CLI flattens this first page without reporting whether another page exists.
_RELATION_PAGE_SIZE = 100
_WEB = "https://linear.app"
_STATE_TYPES = {
    "backlog": "not_started",
    "triage": "not_started",
    "unstarted": "not_started",
    "started": "running",
    "completed": "done",
    "canceled": "dropped",
    "duplicate": "dropped",
}


def _object(value: object, required: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise TrackerError(Reason.UNREADABLE_OUTPUT)
    if value.get("errors") or not set(required.split()) <= value.keys():
        raise TrackerError(Reason.PARTIAL)
    return value


def _rows(value: object, *, issue_members: bool = False) -> list[object]:
    if isinstance(value, dict) and value.get("errors"):
        raise TrackerError(Reason.PARTIAL)
    if not isinstance(value, list):
        raise TrackerError(Reason.UNREADABLE_OUTPUT)
    if not issue_members and len(value) >= _ROW_LIMIT:
        raise TrackerError(Reason.LIMIT_EXCEEDED)
    return value


def _entity_slug(value: object, workspace: str, entity: str) -> str:
    if isinstance(value, str) and grammar.is_line(value) and not any(map(str.isspace, value)):
        url = urlsplit(value)
        parts = url.path.split("/")
        if (
            url.scheme == "https"
            and url.netloc.lower() == "linear.app"
            and parts[:3] == ["", workspace, entity]
            and len(parts) >= 4
            and parts[3]
        ):
            return parts[3]
    raise TrackerError(Reason.PARTIAL)


def _name(value: object) -> str:
    name = grammar.string(value, 2048)
    if not name.strip():
        raise TrackerError(Reason.UNREADABLE_OUTPUT)
    return name


def _title(name: str) -> str:
    shown, _ = link_hosts.hosts_only(redaction_rows._base_secrets(name))  # noqa: SLF001
    return redaction_rows.HEADERS.cover(shown, name)


def _date(
    label: model.DateLabel, value: object, *, calendar: bool = False, required: bool = False
) -> model.ItemDate | None:
    if value is None and not required:
        return None
    text = grammar.string(value, 35)
    if calendar:
        if date.fromisoformat(text).isoformat() != text:
            raise TrackerError(Reason.UNREADABLE_OUTPUT)
    elif not grammar.is_timestamp(text):
        raise TrackerError(Reason.UNREADABLE_OUTPUT)
    return model.ItemDate(label, text)


def _slug(kind: str, workspace: str, identity: str) -> str:
    digest = hashlib.sha256(f"{workspace}\0{identity}".encode()).hexdigest()[:32]
    return f"linear-{kind}-{digest}"


def _project(
    child: TrackerCLI, root: tuple[str, ...], workspace: str, selector: str
) -> dict[str, object]:
    row = _object(
        child.read_json((*root, "project", "view", selector, "--json", "--no-pager")),
        "id name url targetDate updatedAt completedAt",
    )
    _entity_slug(row["url"], workspace, "project")
    slug_id = row.get("slugId")
    if tracker_source.is_linear_id(selector):
        matches = selector == tracker_source.linear_id(row["id"])
    elif urlsplit(selector).netloc:
        slug = _entity_slug(selector, workspace, "project")
        matches = bool(slug_id) and slug_id in (slug, slug.rsplit("-", 1)[-1])
    else:
        matches = selector in (row["name"], slug_id)
    if not matches:
        raise TrackerError(Reason.PARTIAL)
    return row


def _milestone_rows(
    child: TrackerCLI, root: tuple[str, ...], project_id: str, *, optional: bool = False
) -> dict[str, dict[str, object]]:
    result = child.read_json(
        (*root, "milestone", "list", "--project", project_id, "--limit", "all", "--json"),
        optional=optional,
    )
    milestones = {}
    for value in _rows(result):
        row = _object(value, "id name project targetDate")
        identity = tracker_source.linear_id(row["id"])
        parent = _object(row["project"], "id")
        if tracker_source.linear_id(parent["id"]) != project_id or identity in milestones:
            raise TrackerError(Reason.PARTIAL)
        milestones[identity] = row
    return milestones


def _milestone(
    child: TrackerCLI, root: tuple[str, ...], project_id: str, selector: str
) -> tuple[str, str, model.ItemDate | None]:
    matches = []
    by_id = tracker_source.is_linear_id(selector)
    if not by_id:
        selector = grammar.folded(selector)
    for identity, row in _milestone_rows(child, root, project_id).items():
        name = _name(row["name"])
        target = _date("Target", row["targetDate"], calendar=True)
        if selector == (identity if by_id else grammar.folded(name)):
            matches.append((identity, name, target))
    if len(matches) > 1:
        raise TrackerError(Reason.PARTIAL)
    if not matches:
        raise TrackerError(Reason.NOT_FOUND)
    return matches[0]


def _milestone_descriptions(
    child: TrackerCLI, workspace: str, project_id: str
) -> dict[str, str | None]:
    try:
        response = child.read_json(
            (
                "--workspace",
                workspace,
                "api",
                LINEAR_MILESTONE_QUERY,
                "--variables-json",
                json.dumps({"id": project_id}),
            ),
            optional=True,
        )
        data = _object(_object(response, "data")["data"], "project")
        project = _object(data["project"], "id projectMilestones")
        connection = _object(project["projectMilestones"], "nodes pageInfo")
        if tracker_source.linear_id(project["id"]) != project_id or (
            _object(connection["pageInfo"], "hasNextPage")["hasNextPage"] is not False
        ):
            return {}
        nodes = grammar.array(connection["nodes"], LINEAR_MILESTONE_LIMIT)
    except (ValueError, TrackerError):
        return {}
    descriptions = {}
    for value in nodes:
        try:
            row = _object(value, "id project description")
            identity = tracker_source.linear_id(row["id"])
            parent = _object(row["project"], "id")
            if tracker_source.linear_id(parent["id"]) != project_id:
                continue
        except (ValueError, TrackerError):
            continue
        if identity in descriptions:
            return {}
        descriptions[identity] = markdown.description_done_when(row["description"], maximum=2048)
    return descriptions


def _project_steps(
    child: TrackerCLI,
    root: tuple[str, ...],
    workspace: str,
    project_id: str,
    rows: list[object],
    lanes: tuple[model.Lane, ...],
) -> tuple[model.Step, ...] | None:
    placements: dict[str, list[str]] = {}
    shared = []
    try:
        for value, lane in zip(rows, lanes, strict=True):
            member = _object(value, "projectMilestone")["projectMilestone"]
            if member is None:
                shared.append(lane.slug)
                continue
            identity = tracker_source.linear_id(_object(member, "id")["id"])
            placements.setdefault(identity, []).append(lane.slug)
        if not placements:
            return ()
        milestones = _milestone_rows(child, root, project_id, optional=True)
        ordered = []
        for identity in placements:
            row = milestones[identity]
            order = row.get("sortOrder")
            if (
                isinstance(order, bool)
                or not isinstance(order, (int, float))
                or (isinstance(order, float) and not math.isfinite(order))
            ):
                return None
            ordered.append((order, identity, _name(row["name"])))
    except (KeyError, ValueError, TrackerError):
        return None
    descriptions = _milestone_descriptions(child, workspace, project_id)
    steps = [
        model.Step(
            number,
            name,
            descriptions.get(identity),
            tuple(placements[identity]),
        )
        for number, (_, identity, name) in enumerate(sorted(ordered), 1)
    ]
    if shared:
        steps.append(model.Step.across_all(tuple(shared)))
    return tuple(steps)


def _lane(
    value: object,
    source: tracker_source.LinearDeclaration,
    project_id: str,
    milestone_id: str | None,
    goal_id: str,
    words: tracker_statuses.UnmappedWords,
) -> model.Lane:
    row = _object(value, "id title url state project updatedAt")
    url_key = _entity_slug(row["url"], source.workspace, "issue")
    parent = row["project"]
    if parent is None or tracker_source.linear_id(_object(parent, "id")["id"]) != project_id:
        raise TrackerError(Reason.PARTIAL)
    if milestone_id is not None:
        member = row.get("projectMilestone")
        if member is None or tracker_source.linear_id(_object(member, "id")["id"]) != milestone_id:
            raise TrackerError(Reason.PARTIAL)
    identity = tracker_source.linear_id(row["id"])
    workflow = _object(row["state"], "name type")
    name = grammar.string(workflow["name"], 128)
    mapped = source.words.get(grammar.folded(name))
    if mapped is None:
        words.add(name)
    group = grammar.string(workflow["type"], 64)
    state = mapped or _STATE_TYPES.get(group, markdown.STATUS_UNKNOWN)
    reason = None
    if mapped in ("blocked", "waiting", "dropped"):
        reason = f"The tracker's status is {name}."
    elif state == "dropped":
        reason = "Marked as a duplicate." if group == "duplicate" else "Canceled in the tracker."
    return model.Lane(
        _slug("issue", source.workspace, identity),
        _title(_name(row["title"])),
        None,
        (goal_id,),
        model.Source("linear issue", "Linear issue", _WEB),
        date=_date("Updated", row["updatedAt"], required=True),
        state=state,
        state_reason=reason,
        issue=_issue(row.get("identifier"), url_key, source.workspace, source.branch_repos),
        tracker_issue_id=identity,
        additional_dates=tuple(
            stamp
            for stamp in (
                _date("Due", row.get("dueDate"), calendar=True),
                _date("Completed", row.get("completedAt")),
            )
            if stamp is not None
        ),
    )


def _issue(
    identifier: object, url_key: str, workspace: str, branch_repos: tuple[str, ...] | None
) -> model.IssueRef | None:
    # A key the issue's own address does not repeat links nothing, and the read still counts.
    if not isinstance(identifier, str) or links.LINEAR_KEY.fullmatch(identifier) is None:
        return None
    if identifier.casefold() != url_key.casefold():
        return None
    return model.IssueRef("linear", workspace, identifier, branch_repos)


def _project_address(row: dict[str, object], workspace: str) -> model.Address | None:
    # The URL's own slug carries the project name; only the short ID it ends with is kept.
    slug_id = row.get("slugId")
    if not isinstance(slug_id, str) or links.LINEAR_SLUG_ID.fullmatch(slug_id) is None:
        return None
    slug = _entity_slug(row["url"], workspace, "project")
    if slug != slug_id and not slug.endswith(f"-{slug_id}"):
        return None
    return links.linear_project(workspace, slug_id)


def _blockers(value: object, workspace: str, lane: model.Lane) -> model.Blockers | None:
    try:
        issue_row = _object(value, "inverseRelations")
        relations = issue_row["inverseRelations"]
        if not isinstance(relations, list) or len(relations) >= _RELATION_PAGE_SIZE:
            raise grammar.SettingsError
        entries: dict[str, model.Blocker] = {}
        identities: dict[str, str] = {}
        for relation in relations:
            row = _object(relation, "type")
            kind = row["type"]
            if kind == "related":
                continue
            if kind != "blocks":
                raise grammar.SettingsError
            blocker = _object(row.get("issue"), "id identifier")
            identity = tracker_source.linear_id(blocker["id"])
            key = grammar.string(blocker["identifier"], 20)
            if links.LINEAR_KEY.fullmatch(key) is None:
                raise grammar.SettingsError
            entry = model.Blocker(
                model.IssueRef("linear", workspace, key), _slug("issue", workspace, identity)
            )
            if entry.item_id == lane.slug or key == issue_row.get("identifier"):
                raise grammar.SettingsError
            if entries.setdefault(identity, entry) != entry:
                raise grammar.SettingsError
            if identities.setdefault(key, identity) != identity:
                raise grammar.SettingsError
    except (ValueError, TrackerError):
        return None
    return model.Blockers(
        tuple(entries.values())[: model.MAX_BLOCKERS], max(0, len(entries) - model.MAX_BLOCKERS)
    )


def _labels(row: dict[str, object]) -> frozenset[str]:
    label_rows = _rows(row["labels"])
    if len(label_rows) >= _LABEL_PAGE_SIZE:
        raise TrackerError(Reason.PARTIAL)
    return frozenset(_name(_object(label, "name")["name"]) for label in label_rows)


def _blocked_labels(value: object, configured: tuple[str, ...]) -> model.BlockedLabels | None:
    if not configured:
        return None
    try:
        labels = _labels(_object(value, "labels"))
    except (ValueError, TrackerError):
        return model.BlockedLabels(None)
    return model.BlockedLabels(labels.intersection(configured))


def _ask_issue(value: object, lane: model.Lane, viewer: str) -> model.TrackerAskIssue:
    row = _object(value, "assignee labels state")
    assignee = row["assignee"]
    assigned_id = (
        tracker_source.linear_id(_object(assignee, "id")["id"]) if assignee is not None else None
    )
    labels = _labels(row)
    state = grammar.string(_object(row["state"], "type")["type"], 64)
    if state not in _STATE_TYPES:
        raise TrackerError(Reason.PARTIAL)
    # An issue's provider workflow type determines whether it is open, even with a custom lane word.
    is_open = _STATE_TYPES[state] not in ("done", "dropped")
    return model.TrackerAskIssue(lane, is_open and assigned_id == viewer, labels)


def _ask_read(
    source: tracker_source.LinearDeclaration,
    child: TrackerCLI,
    rows: list[object],
    lanes: tuple[model.Lane, ...],
) -> model.TrackerAskRead | None:
    if not source.ask_labels:
        return None
    try:
        response = child.read_json(("--workspace", source.workspace, "api", LINEAR_VIEWER_QUERY))
        data = _object(_object(response, "data")["data"], "viewer")
        viewer = tracker_source.linear_id(_object(data["viewer"], "id")["id"])
        issues = tuple(_ask_issue(row, lane, viewer) for row, lane in zip(rows, lanes, strict=True))
    except (ValueError, TrackerError):
        # Issue membership already passed its own completeness checks.
        return None
    return model.TrackerAskRead(viewer, issues)


def _text_rows(
    child: TrackerCLI, workspace: str, ids: dict[str, model.Lane]
) -> dict[str, dict[str, object]]:
    response = child.read_json(
        (
            "--workspace",
            workspace,
            "api",
            LINEAR_ISSUE_TEXT_QUERY,
            "--variables-json",
            json.dumps({"ids": list(ids)}),
        ),
        optional=True,
    )
    data = _object(_object(response, "data")["data"], "issues")
    issues = _object(data["issues"], "nodes pageInfo")
    if _object(issues["pageInfo"], "hasNextPage")["hasNextPage"] is not False:
        raise TrackerError(Reason.PARTIAL)
    rows = {}
    for value in grammar.array(issues["nodes"], len(ids)):
        row = _object(value, "id updatedAt description")
        identity = tracker_source.linear_id(row["id"])
        if identity not in ids or identity in rows:
            raise TrackerError(Reason.PARTIAL)
        rows[identity] = row
    return rows


def read_issue_text(
    source: tracker_source.Declaration, child: TrackerCLI, lanes: tuple[model.Lane, ...]
) -> dict[str, model.IssueText]:
    if not isinstance(source, tracker_source.LinearDeclaration):
        raise TrackerError(Reason.UNREADABLE_OUTPUT)
    requested = ((lane.tracker_issue_id, lane) for lane in lanes if lane.tracker_issue_id)
    texts = {}
    for batch in batched(requested, ISSUE_TEXT_BATCH_SIZE):
        ids = dict(batch)
        try:
            entries = _text_rows(child, source.workspace, ids)
        except (ValueError, TrackerError):
            continue
        for identity, row in entries.items():
            lane = ids[identity]
            if lane.date and lane.date.value == row["updatedAt"]:
                body = row["description"]
                if (body is None or isinstance(body, str)) and (
                    text := markdown.issue_text(body or "")
                ):
                    texts[lane.slug] = text
    return texts


def _read(source: tracker_source.LinearDeclaration, child: TrackerCLI) -> model.TrackerData:
    root = ("--workspace", source.workspace, "--no-input")
    project = _project(child, root, source.workspace, source.project)
    project_id = tracker_source.linear_id(project["id"])
    name = _name(project["name"])
    target = _date("Target", project["targetDate"], calendar=True)
    updated = _date("Updated", project["updatedAt"], required=True)
    completed = _date("Completed", project["completedAt"])
    additional_dates = tuple(stamp for stamp in (updated, completed) if stamp is not None)
    milestone_id = None
    milestone_scope: tuple[str, ...] = ()
    if source.milestone is not None:
        milestone_id, name, target = _milestone(child, root, project_id, source.milestone)
        additional_dates = ()
        milestone_scope = ("--milestone", milestone_id)
    goal_id = _slug(source.kind, source.workspace, milestone_id or project_id)
    result = child.read_json(
        (
            *root,
            "issue",
            "query",
            "--project",
            project_id,
            *milestone_scope,
            "--all-teams",
            "--limit",
            str(_ROW_LIMIT + 1),
            "--json",
            "--no-pager",
        )
    )
    members = _rows(result, issue_members=True)
    if len(members) > _ROW_LIMIT + 1:
        raise TrackerError(Reason.LIMIT_EXCEEDED)
    cap = _ROW_LIMIT if len(members) > _ROW_LIMIT else None
    rows = members[:_ROW_LIMIT]
    words = tracker_statuses.UnmappedWords()
    lanes = tuple(_lane(row, source, project_id, milestone_id, goal_id, words) for row in rows)
    slugs = tuple(lane.slug for lane in lanes)
    identities = set(slugs)
    if len(identities) != len(slugs):
        raise TrackerError(Reason.PARTIAL)
    if cap is not None:
        witness = _lane(
            members[cap],
            source,
            project_id,
            milestone_id,
            goal_id,
            tracker_statuses.UnmappedWords(),
        )
        if witness.slug in identities:
            raise TrackerError(Reason.PARTIAL)
    origin = model.Origin(
        model.Source(
            f"linear {source.kind}", tracker_source.LINEAR_SOURCE_LABELS[source.kind], _WEB
        ),
        date=target,
        additional_dates=additional_dates,
    )
    ask_read = None if cap else _ask_read(source, child, rows, lanes)
    steps = (
        _project_steps(child, root, source.workspace, project_id, rows, lanes)
        if milestone_id is None
        else ()
    )
    lanes = tuple(
        replace(
            lane,
            blockers=_blockers(row, source.workspace, lane),
            blocked_labels=_blocked_labels(row, source.blocked_labels),
        )
        for row, lane in zip(rows, lanes, strict=True)
    )
    goal = model.Goal(
        goal_id,
        _title(name),
        source.done_when,
        origin,
        slugs,
        steps or (),
        item_cap=cap,
        steps_measured=milestone_id is not None
        or (steps is not None and (bool(steps) or cap is None)),
    )
    return model.TrackerData(
        (goal,),
        lanes,
        ask_read=ask_read,
        source_address=_project_address(project, source.workspace),
        status_words=words.snapshot(),
    )


def read(source: tracker_source.Declaration, child: TrackerCLI) -> model.TrackerData:
    if not isinstance(source, tracker_source.LinearDeclaration):
        raise TrackerError(Reason.UNREADABLE_OUTPUT)
    try:
        return _read(source, child)
    except ValueError:
        raise TrackerError(Reason.UNREADABLE_OUTPUT) from None
