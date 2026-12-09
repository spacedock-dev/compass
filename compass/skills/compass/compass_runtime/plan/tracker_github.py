"""Read complete GitHub Plan collections through fixed, host-pinned gh queries."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, date, datetime
from hashlib import sha256
from itertools import batched, islice
from typing import TYPE_CHECKING, Literal

from . import grammar, links, model, tracker_source, tracker_statuses
from .markdown import STATUS_UNKNOWN, description_done_when, issue_text
from .tracker_cli import GITHUB_API, GITHUB_GRAPHQL, Reason, TrackerError

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from .tracker_cli import TrackerCLI

_HOST = "github.com"
_WEB = "https://github.com"
_MAX_ITEMS = 200
_PAGE_SIZE = 50
_MAX_PAGES = 8
_MAX_FIELDS = 100
_MAX_ASK_MEMBERS = 20
# A full 200-item read leaves room for step and membership calls within the 32-call budget.
_OPTIONAL_BATCH_SIZE = 20
_MAX_GRAPHQL_INT = 2**31 - 1
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_LOGIN = re.compile(r"[A-Za-z0-9_-]{1,128}(?:\[bot\])?")
_CLOSED_STATES = {"COMPLETED": "done", "NOT_PLANNED": "dropped", "DUPLICATE": "dropped"}

_CONNECTION = "totalCount pageInfo { hasNextPage endCursor }"
_ISSUE = "id number title url state stateReason updatedAt"

# The issue-list milestone filter uses search. The milestone connection gives its own
# issue-only count and cursors without conflating pull requests with issues.
MILESTONE_QUERY = f"""
query MilestoneIssues($id: ID!, $cursor: String) {{
  node(id: $id) {{
    ... on Milestone {{
      id number url
      issues(first: {_PAGE_SIZE}, after: $cursor, states: [OPEN, CLOSED]) {{
        {_CONNECTION} nodes {{ {_ISSUE} }}
      }}
    }}
  }}
}}
"""

# gh issue view's nested subIssues has no pageInfo or child stateReason.
PARENT_QUERY = f"""
query SubIssues($owner: String!, $repo: String!, $number: Int!, $cursor: String) {{
  repository(owner: $owner, name: $repo) {{
    issue(number: $number) {{
      id number title url
      subIssues(first: {_PAGE_SIZE}, after: $cursor) {{
        {_CONNECTION} nodes {{
          {_ISSUE} subIssues(first: 1) {{ totalCount }}
        }}
      }}
    }}
  }}
}}
"""

STEP_CHILDREN_QUERY = f"""
query StepChildren($id: ID!, $cursor: String) {{
  node(id: $id) {{
    ... on Issue {{
      id
      subIssues(first: {_PAGE_SIZE}, after: $cursor) {{
        {_CONNECTION} nodes {{ {_ISSUE} }}
      }}
    }}
  }}
}}
"""

PROJECT_FIELDS_QUERY = f"""
query ProjectFields($owner: String!, $number: Int!) {{
  repositoryOwner(login: $owner) {{
    ... on ProjectV2Owner {{
      projectV2(number: $number) {{
        id number title url
        fields(first: {_MAX_FIELDS}) {{
          {_CONNECTION}
          nodes {{ type: __typename ... on ProjectV2FieldCommon {{ id name }} }}
        }}
      }}
    }}
  }}
}}
"""

# item-list flattens field names and omits the issue's state and close reason.
PROJECT_ITEMS_QUERY = f"""
query ProjectIssues($id: ID!, $status: String!, $cursor: String) {{
  node(id: $id) {{
    ... on ProjectV2 {{
      id
      statusField: field(name: $status) {{ ... on ProjectV2SingleSelectField {{ id }} }}
      items(first: {_PAGE_SIZE}, after: $cursor, archivedStates: [ARCHIVED, NOT_ARCHIVED]) {{
        {_CONNECTION}
        nodes {{
          id
          content {{ __typename ... on Issue {{ {_ISSUE} }} }}
          status: fieldValueByName(name: $status) {{
            __typename
            ... on ProjectV2ItemFieldSingleSelectValue {{
              name
              field {{ ... on ProjectV2SingleSelectField {{ id }} }}
            }}
          }}
        }}
      }}
    }}
  }}
}}
"""

PROJECT_PLACEMENT_QUERY = f"""
query ProjectPlacement($id: ID!, $cursor: String) {{
  node(id: $id) {{
    ... on ProjectV2 {{
      id
      items(first: {_PAGE_SIZE}, after: $cursor, archivedStates: [ARCHIVED, NOT_ARCHIVED]) {{
        {_CONNECTION}
        nodes {{
          id
          content {{ __typename ... on Issue {{ id milestone {{ number title url dueOn }} }} }}
        }}
      }}
    }}
  }}
}}
"""

ISSUE_COMPLETION_QUERY = """
query IssueCompletion($id: ID!) {
  node(id: $id) { ... on Issue { id number url body } }
}
"""

ISSUE_TEXT_QUERY = """
query IssueText($ids: [ID!]!) {
  nodes(ids: $ids) { ... on Issue { id number url updatedAt body } }
}
"""

ISSUE_ASKS_QUERY = f"""
query IssueAsks($ids: [ID!]!) {{
  viewer {{ login }}
  nodes(ids: $ids) {{
    ... on Issue {{
      id number url state stateReason updatedAt
      labels(first: {_MAX_ASK_MEMBERS + 1}) {{ {_CONNECTION} nodes {{ name }} }}
      assignees(first: {_MAX_ASK_MEMBERS + 1}) {{ {_CONNECTION} nodes {{ login }} }}
    }}
  }}
}}
"""

ISSUE_LABELS_QUERY = f"""
query IssueLabels($ids: [ID!]!) {{
  nodes(ids: $ids) {{
    ... on Issue {{
      id number url
      labels(first: {_MAX_ASK_MEMBERS + 1}) {{ {_CONNECTION} nodes {{ name }} }}
    }}
  }}
}}
"""

ISSUE_BLOCKERS_QUERY = f"""
query IssueBlockers($ids: [ID!]!) {{
  nodes(ids: $ids) {{
    ... on Issue {{
      id number url
      blockedBy(first: {model.MAX_BLOCKERS}) {{
        totalCount nodes {{ id number url repository {{ nameWithOwner visibility }} }}
      }}
    }}
  }}
}}
"""

type Record = dict[str, object]
type ProjectStatus = tuple[str, str | None]
type IssueRow = tuple[Record, ProjectStatus | None]
type PageReader = Callable[[str | None], tuple[str, Record]]


def _has_graphql_target_data(data: object) -> bool:
    # A failed lookup can still return the query's wrapper objects around a null target.
    # The top-level viewer can resolve independently of that target.
    remaining = (
        [value for key, value in data.items() if key != "viewer"]
        if isinstance(data, dict)
        else [data]
    )
    while remaining:
        value = remaining.pop()
        if isinstance(value, dict):
            remaining.extend(value.values())
        elif value is not None:
            return True
    return False


def _graphql(
    child: TrackerCLI,
    query: str,
    *variables: str,
    cursor: str | None = None,
    optional: bool = False,
) -> Record:
    args = ("api", GITHUB_GRAPHQL, "--hostname", _HOST, "-f", f"query={query}", *variables)
    if cursor is not None:
        # Raw fields carry opaque cursors without gh's typed-field or file expansion.
        args += ("-f", f"variables[cursor]={cursor}")
    envelope = grammar.dictionary(child.read_json(args, optional=optional))
    if "errors" in envelope:
        errors = envelope["errors"]
        if not isinstance(errors, list):
            raise grammar.SettingsError
        if errors:
            kinds = [grammar.dictionary(error).get("type") for error in errors]
            if _has_graphql_target_data(envelope.get("data")):
                raise TrackerError(Reason.PARTIAL)
            if all(kind in ("NOT_FOUND", "FORBIDDEN", "INSUFFICIENT_SCOPES") for kind in kinds):
                raise TrackerError(Reason.NOT_FOUND)
            if any(kind == "RATE_LIMITED" for kind in kinds):
                raise TrackerError(Reason.RATE_LIMITED)
            raise TrackerError(Reason.CLI_FAILED)
    return grammar.dictionary(envelope["data"])


def _lookup(record: Record, key: str) -> Record:
    value = record[key]
    if value is None:
        raise TrackerError(Reason.NOT_FOUND)
    return grammar.dictionary(value)


def _page(record: Record, *, limit: int | None, size: int) -> tuple[int, list[Record], str | None]:
    total = record["totalCount"]
    if type(total) is not int or total < 0:
        raise grammar.SettingsError
    if limit is not None and total > limit:
        raise TrackerError(Reason.LIMIT_EXCEEDED)
    values = record["nodes"]
    if not isinstance(values, list):
        raise grammar.SettingsError
    if len(values) > size:
        raise TrackerError(Reason.LIMIT_EXCEEDED)
    if any(item is None for item in values):
        raise TrackerError(Reason.PARTIAL)
    info = grammar.dictionary(record["pageInfo"])
    next_page = grammar.boolean(info["hasNextPage"])
    raw_cursor = info["endCursor"]
    cursor = None if raw_cursor is None else grammar.string(raw_cursor, 1024)
    if next_page and (not cursor or not values):
        raise TrackerError(Reason.PARTIAL)
    return total, [grammar.dictionary(item) for item in values], cursor if next_page else None


def _members(
    read_page: PageReader, identity: str, *, allow_cap: bool = False
) -> tuple[tuple[Record, ...], int | None]:
    total = None
    cursor = None
    cursors: set[str] = set()
    rows: dict[str, Record] = {}
    for _ in range(_MAX_PAGES):
        observed_id, connection = read_page(cursor)
        if observed_id != identity:
            raise TrackerError(Reason.PARTIAL)
        count, nodes, cursor = _page(
            connection, limit=None if allow_cap else _MAX_ITEMS, size=_PAGE_SIZE
        )
        if total is not None and count != total:
            raise TrackerError(Reason.PARTIAL)
        total = count
        for node in nodes:
            node_id = tracker_source.node_id(node["id"])
            if node_id in rows:
                raise TrackerError(Reason.PARTIAL)
            rows[node_id] = node
        if cursor is None and len(rows) == total and total <= _MAX_ITEMS:
            return tuple(rows.values()), None
        if (cursor is None and len(rows) != total) or (
            cursor is not None and (cursor in cursors or len(rows) >= total)
        ):
            raise TrackerError(Reason.PARTIAL)
        if allow_cap and count > _MAX_ITEMS and len(rows) >= _MAX_ITEMS:
            return tuple(islice(rows.values(), _MAX_ITEMS)), _MAX_ITEMS
        if cursor is not None:
            cursors.add(cursor)
    raise TrackerError(Reason.LIMIT_EXCEEDED)


def _slug(kind: str, identity: str) -> str:
    # Node IDs can encode repository details and are not always slug-shaped.
    digest = sha256(identity.encode("ascii")).hexdigest()[:32]
    slug = f"github-{kind}-{digest}"
    if not grammar.is_safe_lane_id(slug):
        raise grammar.SettingsError
    return slug


def _title(raw: object) -> str:
    title = grammar.string(raw, 4096)
    if not title.strip():
        raise grammar.SettingsError
    return title


def _item_date(
    raw: object, label: Literal["Due", "Updated"], *, allow_day: bool = False
) -> model.ItemDate | None:
    if raw is None:
        return None
    value = grammar.string(raw, 35)
    if allow_day and _DAY.fullmatch(value):
        date.fromisoformat(value)
    elif not grammar.is_timestamp(value):
        raise grammar.SettingsError
    return model.ItemDate(label, value)


def _repo_url(raw: object, kind: str, number: int) -> str:
    url = grammar.string(raw, 240)
    prefix = f"{_WEB}/"
    suffix = f"/{kind}/{number}"
    if not url.startswith(prefix) or not url.endswith(suffix):
        raise grammar.SettingsError
    return tracker_source.repository(url[len(prefix) : -len(suffix)])


def _issue_ref(issue: Record) -> model.IssueRef:
    number = grammar.integer(issue["number"], _MAX_GRAPHQL_INT)
    return model.IssueRef("github", _repo_url(issue["url"], "issues", number), str(number))


def _issue_status(issue: Record) -> tuple[str | None, str | None]:
    raw_state = issue.get("state")
    raw_reason = issue.get("stateReason")
    state = None if raw_state in (None, "") else grammar.string(raw_state, 64)
    reason = None if raw_reason in (None, "") else grammar.string(raw_reason, 64)
    if (state == "OPEN" and reason not in (None, "REOPENED")) or (
        state == "CLOSED" and reason == "REOPENED"
    ):
        return None, reason
    return state, reason


def _issue_state(issue: Record) -> str | None:
    state, reason = _issue_status(issue)
    if state is None:
        return None
    if state == "OPEN":
        return "not_started"
    if state == "CLOSED":
        return None if reason is None else _CLOSED_STATES.get(reason, STATUS_UNKNOWN)
    return STATUS_UNKNOWN


def _goal(
    kind: str,
    identity: str,
    title: object,
    due: model.ItemDate | None = None,
    *,
    done_when: str | None = None,
) -> model.Goal:
    source = model.Source(f"github {kind}", tracker_source.GITHUB_SOURCE_LABELS[kind], _WEB)
    return model.Goal(
        _slug(kind, identity), _title(title), done_when, model.Origin(source, date=due)
    )


def _viewer(data: Record) -> str | None:
    viewer = data.get("viewer")
    login = viewer.get("login") if isinstance(viewer, dict) else None
    return login.lower() if isinstance(login, str) and _LOGIN.fullmatch(login) else None


type IssueBatch = tuple[tuple[str, model.Lane], ...]


def _issue_nodes(child: TrackerCLI, query: str, batch: IssueBatch) -> tuple[Record, list[object]]:
    variables = tuple(
        value for identity, _ in batch for value in ("-f", f"variables[ids][]={identity}")
    )
    # An empty source still needs the signed-in account to measure zero asks.
    data = _graphql(child, query, *(variables or ("-f", "variables[ids][]")), optional=True)
    values = grammar.array(data["nodes"], len(batch), min_items=len(batch))
    return data, values


def _issue_details(
    child: TrackerCLI, query: str, batch: IssueBatch
) -> tuple[Record, tuple[Record, ...]]:
    data, values = _issue_nodes(child, query, batch)
    return data, tuple(grammar.dictionary(row) for row in values)


def _same_issue(row: Record, identity: str, lane: model.Lane) -> bool:
    return row["id"] == identity and _issue_ref(row) == lane.issue


def _ask_values(issue: Record, field: str, key: str) -> set[str]:
    total, nodes, cursor = _page(
        grammar.dictionary(issue[field]), limit=_MAX_ASK_MEMBERS, size=_MAX_ASK_MEMBERS
    )
    values = {grammar.string(node[key], 128) for node in nodes}
    if key == "login":
        if any(not _LOGIN.fullmatch(login) for login in values):
            raise grammar.SettingsError
        values = {login.lower() for login in values}
    if cursor is not None or total != len(nodes) or len(values) != total:
        raise TrackerError(Reason.PARTIAL)
    if key == "name" and any(not name.strip() for name in values):
        raise grammar.SettingsError
    return values


def _ask_read(child: TrackerCLI, batches: tuple[IssueBatch, ...]) -> model.TrackerAskRead | None:
    viewer = None
    observations = []
    try:
        for batch in batches or ((),):
            data, rows = _issue_details(child, ISSUE_ASKS_QUERY, batch)
            login = _viewer(data)
            if login is None or (viewer is not None and viewer != login):
                return None
            viewer = login
            for (identity, lane), row in zip(batch, rows, strict=True):
                if (
                    not _same_issue(row, identity, lane)
                    or lane.date is None
                    or row.get("updatedAt") != lane.date.value
                ):
                    return None
                names = _ask_values(row, "labels", "name")
                assignees = _ask_values(row, "assignees", "login")
                state, _ = _issue_status(row)
                if state not in ("OPEN", "CLOSED"):
                    return None
                observations.append(
                    model.TrackerAskIssue(
                        lane, state == "OPEN" and viewer in assignees, frozenset(names)
                    )
                )
    except (KeyError, ValueError, TrackerError):
        return None
    return None if viewer is None else model.TrackerAskRead(viewer, tuple(observations))


def _blocker(value: object) -> model.Blocker:
    row = grammar.dictionary(value)
    repository = grammar.dictionary(row["repository"])
    repo = tracker_source.repository(repository["nameWithOwner"])
    issue = _issue_ref(row)
    if issue.scope != repo:
        raise grammar.SettingsError
    return model.Blocker(
        issue,
        _slug("issue", tracker_source.node_id(row["id"])),
        public_repository=repository.get("visibility") == "PUBLIC",
    )


def _blocker_read(row: Record, identity: str, lane: model.Lane) -> model.Blockers | None:
    try:
        if not _same_issue(row, identity, lane):
            return None
        connection = grammar.dictionary(row["blockedBy"])
        count = connection["totalCount"]
        if type(count) is not int or not 0 <= count <= _MAX_GRAPHQL_INT:
            return None
        length = min(count, model.MAX_BLOCKERS)
        nodes = grammar.array(connection["nodes"], length, min_items=length)
        entries = tuple(_blocker(node) for node in nodes)
        if length != len({entry.issue for entry in entries}) or length != len(
            {entry.item_id for entry in entries}
        ):
            return None
        if any(entry.item_id == lane.slug or entry.issue == lane.issue for entry in entries):
            return None
        return model.Blockers(entries, count - length)
    except (KeyError, ValueError):
        return None


def _blocked_labels(
    child: TrackerCLI, batches: tuple[IssueBatch, ...], configured: tuple[str, ...]
) -> dict[str, frozenset[str]]:
    matches = {}
    for batch in batches:
        try:
            _, rows = _issue_details(child, ISSUE_LABELS_QUERY, batch)
        except (KeyError, ValueError, TrackerError):
            continue
        for (identity, lane), row in zip(batch, rows, strict=True):
            try:
                if _same_issue(row, identity, lane):
                    names = _ask_values(row, "labels", "name")
                    matches[lane.slug] = frozenset(names.intersection(configured))
            except (KeyError, ValueError, TrackerError):
                continue
    return matches


def _enrich(
    source: tracker_source.GitHubDeclaration,
    child: TrackerCLI,
    result: model.TrackerData,
    issues: Sequence[IssueRow],
) -> model.TrackerData:
    batches = tuple(
        batched(
            (
                (tracker_source.node_id(row["id"]), lane)
                for (row, _), lane in zip(issues, result.lanes, strict=True)
            ),
            _OPTIONAL_BATCH_SIZE,
        )
    )
    ask_read = (
        _ask_read(child, batches) if source.ask_labels and not result.goals[0].item_cap else None
    )
    labels = _blocked_labels(child, batches, source.blocked_labels) if source.blocked_labels else {}
    blockers = {}
    for batch in batches:
        try:
            _, rows = _issue_details(child, ISSUE_BLOCKERS_QUERY, batch)
        except (KeyError, ValueError, TrackerError):
            continue
        for (identity, lane), row in zip(batch, rows, strict=True):
            blockers[lane.slug] = _blocker_read(row, identity, lane)
    return replace(
        result,
        ask_read=ask_read,
        lanes=tuple(
            replace(
                lane,
                blockers=blockers.get(lane.slug),
                blocked_labels=model.BlockedLabels(labels.get(lane.slug))
                if source.blocked_labels
                else None,
            )
            for lane in result.lanes
        ),
    )


def _item_text(value: object, identity: str, lane: model.Lane) -> model.IssueText | None:
    try:
        row = grammar.dictionary(value)
        verified = _same_issue(row, identity, lane)
    except (KeyError, ValueError):
        return None
    body = row.get("body")
    if verified and lane.date and row.get("updatedAt") == lane.date.value and isinstance(body, str):
        return issue_text(body)
    return None


def read_issue_text(
    _source: tracker_source.Declaration, child: TrackerCLI, lanes: tuple[model.Lane, ...]
) -> dict[str, model.IssueText]:
    requested = ((lane.tracker_issue_id, lane) for lane in lanes if lane.tracker_issue_id)
    texts = {}
    for batch in batched(requested, _OPTIONAL_BATCH_SIZE):
        try:
            _, rows = _issue_nodes(child, ISSUE_TEXT_QUERY, batch)
        except (KeyError, ValueError, TrackerError):
            continue
        for (identity, lane), row in zip(batch, rows, strict=True):
            if item_text := _item_text(row, identity, lane):
                texts[lane.slug] = item_text
    return texts


def _rows(
    goal: model.Goal,
    issues: Sequence[IssueRow],
    *,
    address: model.Address | None = None,
    repo: str | None = None,
) -> model.TrackerData:
    lanes: dict[str, model.Lane] = {}
    coordinates: set[model.IssueRef] = set()
    project_status_lanes: set[str] = set()
    for issue, project_status in issues:
        coordinate = _issue_ref(issue)
        identity = tracker_source.node_id(issue["id"])
        slug = _slug("issue", identity)
        if (
            slug in lanes
            or coordinate in coordinates
            or (repo is not None and coordinate.scope != repo)
        ):
            raise TrackerError(Reason.PARTIAL)
        coordinates.add(coordinate)
        state: str | None
        if project_status is not None:
            project_status_lanes.add(slug)
            state, reason = project_status
        else:
            state = _issue_state(issue)
            _, close_reason = _issue_status(issue)
            reason = (
                {
                    "NOT_PLANNED": "Closed as not planned.",
                    "DUPLICATE": "Closed as a duplicate.",
                }.get(close_reason or "")
                if state == "dropped"
                else None
            )
        lanes[slug] = model.Lane(
            slug,
            _title(issue["title"]),
            None,
            (goal.id,),
            goal.origin.source,
            date=_item_date(issue.get("updatedAt"), "Updated"),
            state=state,
            state_reason=reason,
            # The issue's own URL was validated above; only its repository and number are kept.
            issue=coordinate,
            tracker_issue_id=identity,
        )
    return model.TrackerData(
        (replace(goal, lanes=tuple(lanes)),),
        tuple(lanes.values()),
        frozenset(project_status_lanes),
        source_address=address,
    )


def _check_repository(
    record: Record, source: tracker_source.RepositoryDeclaration, url_kind: str, url_key: str
) -> None:
    number = grammar.integer(record["number"], _MAX_GRAPHQL_INT)
    if number != source.number or _repo_url(record[url_key], url_kind, number) != source.repo:
        raise grammar.SettingsError


def _milestone(
    source: tracker_source.RepositoryDeclaration, child: TrackerCLI
) -> model.TrackerData:
    info = grammar.dictionary(
        child.read_json(
            (
                "api",
                "--hostname",
                _HOST,
                "--method",
                "GET",
                f"{GITHUB_API}/repos/{source.repo}/milestones/{source.number}",
            )
        )
    )
    _check_repository(info, source, "milestone", "html_url")
    rest_id = tracker_source.node_id(info["node_id"])
    due = _item_date(info["due_on"], "Due", allow_day=True)

    def get_milestone(node_id: str, cursor: str | None) -> Record:
        data = _graphql(
            child,
            MILESTONE_QUERY,
            "-f",
            f"variables[id]={node_id}",
            cursor=cursor,
        )
        milestone = _lookup(data, "node")
        _check_repository(milestone, source, "milestone", "url")
        return milestone

    # A legacy REST node ID may resolve to a current GraphQL ID.
    first = get_milestone(rest_id, None)
    identity = tracker_source.node_id(first["id"])
    goal = _goal("milestone", identity, info["title"], due, done_when=source.done_when)

    def page(cursor: str | None) -> tuple[str, Record]:
        milestone = first if cursor is None else get_milestone(identity, cursor)
        return tracker_source.node_id(milestone["id"]), grammar.dictionary(milestone["issues"])

    members, cap = _members(page, identity, allow_cap=True)
    goal = replace(goal, item_cap=cap)
    issues = [(issue, None) for issue in members]
    result = _rows(
        goal,
        issues,
        address=links.github_repository(source.repo, "milestone", source.number),
        repo=source.repo,
    )
    return _enrich(source, child, result, issues)


def _parent(source: tracker_source.RepositoryDeclaration, child: TrackerCLI) -> model.TrackerData:
    owner, repo = source.repo.split("/")
    variables = (
        "-f",
        f"variables[owner]={owner}",
        "-f",
        f"variables[repo]={repo}",
        "-F",
        f"variables[number]={source.number}",
    )

    def get_parent(cursor: str | None) -> Record:
        data = _graphql(child, PARENT_QUERY, *variables, cursor=cursor)
        parent = _lookup(_lookup(data, "repository"), "issue")
        _check_repository(parent, source, "issues", "url")
        return parent

    first = get_parent(None)
    identity = tracker_source.node_id(first["id"])
    goal = _goal("parent-issue", identity, first["title"], done_when=source.done_when)

    def page(cursor: str | None) -> tuple[str, Record]:
        parent = first if cursor is None else get_parent(cursor)
        return tracker_source.node_id(parent["id"]), grammar.dictionary(parent["subIssues"])

    direct, cap = _members(page, identity, allow_cap=True)
    goal = replace(goal, item_cap=cap)
    issues = [(issue, None) for issue in direct]
    flat = _rows(
        goal,
        issues,
        address=links.github_repository(source.repo, "issues", source.number),
    )
    root_id = _slug("issue", identity)
    root_coordinate = model.IssueRef("github", source.repo, str(source.number))
    if any(lane.slug == root_id or lane.issue == root_coordinate for lane in flat.lanes):
        raise TrackerError(Reason.PARTIAL)
    try:
        placed = None if cap else _parent_steps(source, child, goal, identity, direct, flat)
    except (KeyError, ValueError, TrackerError):
        placed = None
    if placed is not None:
        return placed
    flat = replace(flat, goals=(replace(flat.goals[0], steps_measured=False),))
    return _enrich(source, child, flat, issues)


def _step_children(
    child: TrackerCLI,
    issue: Record,
    expected: int,
) -> tuple[Record, ...]:
    identity = tracker_source.node_id(issue["id"])

    def page(cursor: str | None) -> tuple[str, Record]:
        data = _graphql(
            child,
            STEP_CHILDREN_QUERY,
            "-f",
            f"variables[id]={identity}",
            cursor=cursor,
            optional=True,
        )
        node = _lookup(data, "node")
        connection = grammar.dictionary(node["subIssues"])
        if connection["totalCount"] != expected:
            raise TrackerError(Reason.PARTIAL)
        return tracker_source.node_id(node["id"]), connection

    members, _ = _members(page, identity)
    return members


def _issue_done_when(child: TrackerCLI, issue: Record) -> str | None:
    identity = tracker_source.node_id(issue["id"])
    try:
        data = _graphql(
            child, ISSUE_COMPLETION_QUERY, "-f", f"variables[id]={identity}", optional=True
        )
        row = _lookup(data, "node")
        if row["id"] == identity and _issue_ref(row) == _issue_ref(issue):
            return description_done_when(row.get("body"))
    except (KeyError, ValueError, TrackerError):
        return None
    return None


def _parent_steps(
    source: tracker_source.RepositoryDeclaration,
    child: TrackerCLI,
    goal: model.Goal,
    identity: str,
    direct: tuple[Record, ...],
    flat: model.TrackerData,
) -> model.TrackerData | None:
    counts = []
    for issue in direct:
        count = grammar.dictionary(issue["subIssues"])["totalCount"]
        if type(count) is not int or count < 0:
            return None
        counts.append(count)
    if not any(counts):
        return _enrich(source, child, flat, [(issue, None) for issue in direct])
    if sum(count or 1 for count in counts) > _MAX_ITEMS:
        return None

    issues: list[IssueRow] = []
    steps: list[model.Step] = []
    branches: list[Record] = []
    shared = []
    # A child copied from the parent or its direct items cannot prove a second placement.
    direct_ids = {lane.slug for lane in flat.lanes}
    direct_coordinates = {lane.issue for lane in flat.lanes}
    root_id = _slug("issue", identity)
    root_coordinate = model.IssueRef("github", source.repo, str(source.number))
    reserved_ids = direct_ids | {root_id}
    reserved_coordinates = direct_coordinates | {root_coordinate}
    for issue, lane, count in zip(direct, flat.lanes, counts, strict=True):
        if count == 0:
            shared.append(lane.slug)
            issues.append((issue, None))
            continue
        children = _step_children(child, issue, count)
        items = tuple(_slug("issue", tracker_source.node_id(row["id"])) for row in children)
        if reserved_ids.intersection(items):
            return None
        if any(_issue_ref(row) in reserved_coordinates for row in children):
            return None
        branches.append(issue)
        steps.append(model.Step(len(steps) + 1, _title(issue["title"]), None, items))
        issues.extend((row, None) for row in children)
    result = _rows(
        goal,
        issues,
        address=flat.source_address,
    )
    result = _enrich(source, child, result, issues)
    enriched = tuple(
        replace(step, done_when=_issue_done_when(child, issue))
        for step, issue in zip(steps, branches, strict=True)
    )
    if shared:
        enriched += (model.Step.across_all(tuple(shared)),)
    return replace(result, goals=(replace(result.goals[0], steps=enriched),))


def _project_field(project: Record, wanted: str) -> str:
    total, fields, cursor = _page(
        grammar.dictionary(project["fields"]), limit=_MAX_FIELDS, size=_MAX_FIELDS
    )
    if cursor is not None or total != len(fields):
        raise TrackerError(Reason.PARTIAL)
    by_id: dict[str, tuple[str, str]] = {}
    for field in fields:
        identity = tracker_source.node_id(field["id"])
        if identity in by_id:
            raise TrackerError(Reason.PARTIAL)
        by_id[identity] = grammar.string(field["type"], 64), grammar.string(field["name"], 256)
    kind, name = by_id.get(wanted, ("", ""))
    if kind != "ProjectV2SingleSelectField":
        raise grammar.SettingsError
    if sum(grammar.folded(other) == grammar.folded(name) for _, other in by_id.values()) != 1:
        raise grammar.SettingsError
    return name


def _project_status(
    item: Record, source: tracker_source.ProjectDeclaration, words: tracker_statuses.UnmappedWords
) -> ProjectStatus | None:
    raw = item["status"]
    if raw is None:
        return None
    value = grammar.dictionary(raw)
    if value["__typename"] != "ProjectV2ItemFieldSingleSelectValue":
        raise TrackerError(Reason.PARTIAL)
    field_id = tracker_source.node_id(grammar.dictionary(value["field"])["id"])
    if field_id != source.status_field:
        raise TrackerError(Reason.PARTIAL)
    name = value["name"]
    if name is None:
        return None
    name = grammar.string(name, 256)
    state = source.words.get(grammar.folded(name))
    if state is None:
        words.add(name)
        state = STATUS_UNKNOWN
    return state, f"The tracker's status is {name}." if state in (
        "blocked",
        "waiting",
        "dropped",
    ) else None


def _milestone_due_key(due: object) -> str | None:
    if due is None:
        return None
    if not isinstance(due, str) or not grammar.is_timestamp(due):
        raise grammar.SettingsError
    seconds = datetime.fromisoformat(due).astimezone(UTC).isoformat(timespec="seconds")[:19]
    # datetime truncates the admitted nine-digit fraction to six. Offset normalization
    # changes only whole seconds because the grammar admits minute offsets.
    fraction = re.match(r"[0-9]+", due[20:]) if due[19:20] == "." else None
    digits = fraction[0] if fraction is not None else ""
    return f"{seconds}.{digits.ljust(9, '0')}"


def _project_milestone(value: object, lane: model.Lane) -> tuple[tuple[str, int], model.Step]:
    milestone = grammar.dictionary(value)
    number = grammar.integer(milestone["number"], _MAX_GRAPHQL_INT)
    repo = _repo_url(milestone["url"], "milestone", number)
    if lane.issue is None or repo != lane.issue.scope:
        raise grammar.SettingsError
    return (repo, number), model.Step(
        number,
        _title(milestone["title"]),
        None,
        (),
        _milestone_due_key(milestone["dueOn"]),
        number,
    )


def _milestone_done_when(child: TrackerCLI, repo: str, number: int) -> str | None:
    try:
        row = grammar.dictionary(
            child.read_json(
                (
                    "api",
                    "--hostname",
                    _HOST,
                    "--method",
                    "GET",
                    f"{GITHUB_API}/repos/{repo}/milestones/{number}",
                ),
                optional=True,
            )
        )
        if grammar.integer(row["number"], _MAX_GRAPHQL_INT) == number and (
            _repo_url(row["html_url"], "milestone", number) == repo
        ):
            return description_done_when(row.get("description"))
    except (KeyError, ValueError, TrackerError):
        return None
    return None


def _project_placement(
    child: TrackerCLI, identity: str, expected: dict[str, str], cap: int | None
) -> dict[str, object]:
    def page(cursor: str | None) -> tuple[str, Record]:
        response = _graphql(
            child,
            PROJECT_PLACEMENT_QUERY,
            "-f",
            f"variables[id]={identity}",
            cursor=cursor,
            optional=True,
        )
        node = _lookup(response, "node")
        return tracker_source.node_id(node["id"]), grammar.dictionary(node["items"])

    placed = {}
    members, observed_cap = _members(page, identity, allow_cap=cap is not None)
    if observed_cap != cap:
        raise TrackerError(Reason.PARTIAL)
    for item in members:
        content = _lookup(item, "content")
        if content["__typename"] != "Issue":
            if content["__typename"] not in ("DraftIssue", "PullRequest"):
                raise grammar.SettingsError
            continue
        item_id = tracker_source.node_id(item["id"])
        issue_id = tracker_source.node_id(content["id"])
        if expected.get(item_id) != issue_id:
            raise TrackerError(Reason.PARTIAL)
        placed[item_id] = content["milestone"]
    if placed.keys() != expected.keys():
        raise TrackerError(Reason.PARTIAL)
    return placed


def _project_steps(
    child: TrackerCLI,
    identity: str,
    expected: dict[str, str],
    lanes: tuple[model.Lane, ...],
    cap: int | None,
) -> tuple[tuple[model.Step, tuple[str, int] | None], ...] | None:
    if not lanes:
        return ()
    milestones: dict[tuple[str, int], model.Step] = {}
    placements: dict[tuple[str, int], list[str]] = {}
    shared = []
    try:
        evidence = _project_placement(child, identity, expected, cap)
        for item_id, lane in zip(expected, lanes, strict=True):
            value = evidence[item_id]
            if value is None:
                shared.append(lane.slug)
                continue
            key, step = _project_milestone(value, lane)
            if milestones.setdefault(key, step) != step:
                return None
            placements.setdefault(key, []).append(lane.slug)
    except (KeyError, ValueError, OverflowError, TrackerError):
        return None
    if not milestones:
        return ()

    # Milestone numbers are repository-local. Keep native numbers where possible.
    numbers: set[int] = set()
    next_number = max(step.n for step in milestones.values()) + 1
    steps: list[tuple[model.Step, tuple[str, int] | None]] = []
    for key in sorted(milestones):
        step = milestones[key]
        if step.n in numbers:
            step = replace(step, n=next_number)
            next_number += 1
        numbers.add(step.n)
        steps.append((replace(step, items=tuple(placements[key])), key))
    if shared:
        steps.append((model.Step.across_all(tuple(shared)), None))
    return tuple(steps)


def _project(source: tracker_source.ProjectDeclaration, child: TrackerCLI) -> model.TrackerData:
    data = _graphql(
        child,
        PROJECT_FIELDS_QUERY,
        "-f",
        f"variables[owner]={source.owner}",
        "-F",
        f"variables[number]={source.number}",
    )
    project = _lookup(_lookup(data, "repositoryOwner"), "projectV2")
    number = grammar.integer(project["number"], _MAX_GRAPHQL_INT)
    url = grammar.string(project["url"], 240)
    forms: dict[str, Literal["orgs", "users"]] = {
        f"{_WEB}/{form}/{source.owner}/projects/{number}": form for form in ("orgs", "users")
    }
    form = forms.get(url.lower()) if url.isascii() else None
    if number != source.number or form is None:
        raise grammar.SettingsError
    identity = tracker_source.node_id(project["id"])
    goal = _goal("project", identity, project["title"], done_when=source.done_when)
    name = _project_field(project, source.status_field)

    def page(cursor: str | None) -> tuple[str, Record]:
        response = _graphql(
            child,
            PROJECT_ITEMS_QUERY,
            "-f",
            f"variables[id]={identity}",
            "-f",
            f"variables[status]={name}",
            cursor=cursor,
        )
        node = _lookup(response, "node")
        field = node["statusField"]
        if field is None or grammar.dictionary(field).get("id") != source.status_field:
            raise TrackerError(Reason.PARTIAL)
        return tracker_source.node_id(node["id"]), grammar.dictionary(node["items"])

    issues: list[IssueRow] = []
    expected: dict[str, str] = {}
    words = tracker_statuses.UnmappedWords()
    members, cap = _members(page, identity, allow_cap=True)
    goal = replace(goal, item_cap=cap)
    for item in members:
        raw = item["content"]
        # A redacted item could be an issue and must count against membership coverage.
        if raw is None:
            raise TrackerError(Reason.PARTIAL)
        content = grammar.dictionary(raw)
        kind = content["__typename"]
        if kind == "Issue":
            issues.append((content, _project_status(item, source, words)))
            expected[tracker_source.node_id(item["id"])] = tracker_source.node_id(content["id"])
        elif kind not in ("DraftIssue", "PullRequest"):
            raise grammar.SettingsError
    result = _rows(
        goal,
        issues,
        address=links.github_project(source.owner, form, number),
    )
    placements = _project_steps(child, identity, expected, result.lanes, cap)
    result = _enrich(source, child, result, issues)
    steps = tuple(
        replace(step, done_when=_milestone_done_when(child, *key)) if key is not None else step
        for step, key in placements or ()
    )
    goal = replace(
        result.goals[0],
        steps=steps,
        steps_measured=placements is not None and (bool(steps) or cap is None),
    )
    return replace(result, goals=(goal,), status_words=words.snapshot())


def read(source: tracker_source.Declaration, child: TrackerCLI) -> model.TrackerData:
    try:
        if isinstance(source, tracker_source.ProjectDeclaration):
            return _project(source, child)
        if not isinstance(source, tracker_source.RepositoryDeclaration):
            raise TrackerError(Reason.UNREADABLE_OUTPUT)
        if source.kind == "milestone":
            return _milestone(source, child)
        return _parent(source, child)
    except (KeyError, ValueError):
        raise TrackerError(Reason.UNREADABLE_OUTPUT) from None
