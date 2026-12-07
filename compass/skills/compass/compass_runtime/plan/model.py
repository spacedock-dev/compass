"""Internal plan rows. Publication requires an explicit projection and text redaction."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping

BOARD_GROUPS = ("not_started", "running", "waiting", "blocked", "done", "dropped")
# Keep dependency details readable and bound GitHub response size and plan updates.
MAX_BLOCKERS = 20


@dataclass(frozen=True)
class ItemDate:
    label: DateLabel
    value: str | None


type DateLabel = Literal[
    "Changed", "Proposed, not merged", "from the log", "Due", "Updated", "Target", "Completed"
]


@dataclass(frozen=True)
class Source:
    kind: str
    label: str
    path: str = field(repr=False)
    ref: str | None = None
    commit: str | None = None
    reason: str | None = None
    draft: bool = False
    # What tells two files of one kind in one repository apart, without their paths.
    file_label: str | None = None
    position: int | None = None

    @property
    def display_kind(self) -> str:
        return f"draft {self.kind}" if self.draft else self.kind


@dataclass(frozen=True)
class Origin:
    source: Source
    line: int | None = None
    related_lines: tuple[int, ...] = ()
    date: ItemDate | None = None
    additional_dates: tuple[ItemDate, ...] = ()

    @property
    def commit(self) -> str | None:
        return self.source.commit


@dataclass(frozen=True)
class Step:
    n: int
    name: str
    done_when: str | None
    items: tuple[str, ...]
    due: str | None = None
    milestone_number: int | None = None

    @classmethod
    def across_all(cls, items: tuple[str, ...]) -> Step:
        return cls(0, "Across all steps", None, items)


@dataclass(frozen=True)
class Goal:
    id: str
    title: str
    done: str | None
    origin: Origin
    lanes: tuple[str, ...] = ()
    steps: tuple[Step, ...] = ()
    item_cap: int | None = None
    steps_measured: bool = True

    def ordered_steps(self) -> list[Step]:
        if self.origin.source.kind == "github project":
            return sorted(
                self.steps,
                key=lambda step: (
                    step.n == 0,
                    step.due is None,
                    step.due or "",
                    step.milestone_number or step.n,
                    step.n,
                ),
            )
        return sorted(self.steps, key=lambda step: step.n == 0)


@dataclass(frozen=True)
class Decision:
    title: str
    decided: bool
    origin: Origin


@dataclass(frozen=True)
class Item:
    title: str
    status: str
    origin: Origin
    lane: str | None = field(default=None, repr=False)
    # Lane IDs inside a lane cell that is not exactly one ID. They only make a lane ambiguous.
    mentions: tuple[str, ...] = field(default=(), repr=False)


@dataclass(frozen=True)
class Diagram:
    kind: str
    caption: str
    unredacted_body: str = field(repr=False)
    origin: Origin


@dataclass(frozen=True)
class FolderIdentity:
    path: str = field(repr=False)
    device: int
    inode: int


@dataclass(frozen=True)
class Address:
    """A tracker page rebuilt from validated parts, never from tracker text (`links`)."""

    host: str
    path: tuple[str, ...]
    # The owner, repository, `owner/repository` or workspace a plan privacy marker may match.
    names: tuple[str, ...]


@dataclass(frozen=True)
class IssueRef:
    """A tracker issue's validated identity: GitHub `owner/repo` and number, or a Linear
    workspace and issue key. Links and branch matches are rebuilt from it."""

    provider: Literal["github", "linear"]
    scope: str
    key: str
    # A Linear source's `branch_repos`: the github.com repositories (`owner/repo`, lower case)
    # whose branches may name this issue. None means the source lists none, so any repository does.
    branch_repos: tuple[str, ...] | None = None


@dataclass(frozen=True)
class Blocker:
    issue: IssueRef
    # An ID derived from the provider's node ID or UUID is checked against published membership.
    item_id: str
    public_repository: bool = False


@dataclass(frozen=True)
class Blockers:
    entries: tuple[Blocker, ...]
    omitted: int = 0


@dataclass(frozen=True)
class BlockedLabels:
    # None is an unavailable read. An empty set is a complete nonmatch.
    matches: frozenset[str] | None = field(repr=False)


@dataclass(frozen=True)
class ChecklistLine:
    text: str = field(repr=False)
    checked: bool


@dataclass(frozen=True)
class IssueText:
    summary: str | None = field(repr=False)
    checklist: tuple[ChecklistLine, ...] = ()


@dataclass(frozen=True)
class Lane:
    slug: str
    goal: str | None
    done: str | None
    serves: tuple[str, ...]
    source: Source
    folder: FolderIdentity | None = field(default=None, repr=False)
    folder_reason: str | None = None
    date: ItemDate | None = None
    # None means not measured, never a default group (AGENTS.md "Measured Invariants").
    state: str | None = None
    additional_dates: tuple[ItemDate, ...] = ()
    # Only tracker reads set it; a local lane names no issue.
    issue: IssueRef | None = None
    # Set when sources named different issues for this lane, so no issue is kept. The lane's
    # sessions cannot be known, which is not the same as a lane that names no issue.
    issue_conflict: bool = False
    # A local brief's declared step name. Trackers place items through source membership.
    step: str | None = None
    blockers: Blockers | None = None
    state_reason: str | None = field(default=None, repr=False)
    blocked_labels: BlockedLabels | None = field(default=None, repr=False)
    tracker_folder: bool = False
    tracker_item: bool = False
    issue_text: IssueText | None = None
    tracker_issue_id: str | None = field(default=None, repr=False)


def file_state_reason(state: str | None) -> str | None:
    word = {"blocked": "Blocked", "waiting": "Waiting on you", "dropped": "Dropped"}.get(
        state or ""
    )
    return f"The plan file maps this item to {word}." if word is not None else None


@dataclass(frozen=True)
class TrackerAskIssue:
    lane: Lane
    open_and_assigned: bool
    labels: frozenset[str] = field(repr=False)

    def matches(self, labels: tuple[str, ...]) -> bool:
        return self.open_and_assigned and not self.labels.isdisjoint(labels)


@dataclass(frozen=True)
class TrackerAskRead:
    viewer: str = field(repr=False)
    issues: tuple[TrackerAskIssue, ...]


@dataclass(frozen=True)
class StatusWords:
    unmapped: tuple[str, ...]
    truncated: bool


@dataclass(frozen=True)
class TrackerData:
    """An adapter returns complete membership or a verified prefix marked with an item cap."""

    goals: tuple[Goal, ...]
    lanes: tuple[Lane, ...]
    # Preserves authority when the same issue serves multiple configured goals.
    project_status_lanes: frozenset[str] = frozenset()
    # None means the ask rule was not measured, even when issue membership was complete.
    ask_read: TrackerAskRead | None = field(default=None, repr=False)
    # The page the source read, when its parts were validated.
    source_address: Address | None = None
    # None for a source without configurable status words.
    status_words: StatusWords | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Ask:
    id: str
    text: str | None
    timestamp: str | None
    source: str
    lane: str | None

    @property
    def date(self) -> ItemDate | None:
        return ItemDate("from the log", self.timestamp) if self.timestamp is not None else None


@dataclass(frozen=True)
class PlanModel:
    goals: tuple[Goal, ...]
    decisions: tuple[Decision, ...]
    inventory: tuple[Item, ...]
    tracker: tuple[Item, ...]
    diagrams: tuple[Diagram, ...]
    lanes: tuple[Lane, ...]
    asks: tuple[Ask, ...]
    sources: tuple[Source, ...]
    log_rejected: int | None
    # File tracker rows can name a lane even when it has no local brief.
    file_lane_states: Mapping[str, str | None] = field(default_factory=dict)


@dataclass(frozen=True)
class UnknownStatus:
    origin: Origin
    word: str = field(repr=False)


@dataclass(frozen=True)
class PlanDiagnostics:
    unknown_statuses: tuple[UnknownStatus, ...]
    goal_lane_mismatches: int | None


@dataclass(frozen=True)
class PlanResult:
    model: PlanModel
    diagnostics: PlanDiagnostics = field(repr=False)
