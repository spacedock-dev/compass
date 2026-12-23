"""Read an arc's record, `arcs/<arc>.md`. What it cannot read is an error that names the line."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, NoReturn

if TYPE_CHECKING:
    from collections.abc import Callable

NAME = re.compile(r"[a-z0-9][a-z0-9-]*")
DAY = r"\d{4}-\d\d-\d\d"
FIELDS = (
    "Purpose", "Owner", "Metric", "Read by", "Target", "Reading", "Met", "Cap", "Rhythm",
    "Next landing", "Backlog", "Hold",
)  # fmt: skip
COLUMNS = ["Intent", "Purpose", "Needs", "Range", "Path", "State", "Check", "Decision"]
PATHS = ("simple pull request", "development workflow", "different workflow", "no landing")
# The folders arc.py makes for an arc are `arc-<arc>-` plus one of these.
RESERVED = ("preview", "candidate", "preview-home", "candidate-home")
CANDIDATE = r"([0-9a-f]{12,40}) on ([0-9a-f]{12,40})"
CHECK_CELL = re.compile(rf"(?:{CANDIDATE}|no tree): *(\S.*)")
SAID = rf'"([^"]*\w[^"]*)" +([^\s"][^"]*), *({DAY})'
DECISION_CELL = re.compile(rf"{CANDIDATE}: *(land|no) +{SAID}")
NO_TREE_DECISION = re.compile(rf"no tree: *{SAID}")
CARRIED = re.compile(rf" +carried to {CANDIDATE}$")


class ArcError(Exception):
    """A refusal or a failure, in words an agent can relay."""

    def __init__(self, message: str, code: int = 2) -> None:
        super().__init__(message)
        self.code = code


def say(text: str = "") -> None:
    encoding = sys.stdout.encoding or "utf-8"
    print(text.encode(encoding, "replace").decode(encoding), flush=True)


def candidate_name(tree: str, base: str) -> str:
    """The same tree can arise on two mains and mean different things, so both are in the name."""
    return f"{tree[:12]} on {base[:12]}"


@dataclass(frozen=True)
class Check:
    tree: str  # empty for `no tree`
    base: str
    found: str


@dataclass(frozen=True)
class Decision:
    tree: str
    base: str
    answer: str  # `land` or `no`
    words: str
    who: str
    day: str
    cell: str  # as the person's answer was written, without what it was carried to


@dataclass(frozen=True)
class Row:
    name: str
    purpose: str
    needs: tuple[str, ...]
    base: str  # empty while the Range is `none yet`
    tip: str
    path: str
    state: str
    check: str
    decision: str

    @property
    def landed(self) -> bool:
        return self.state.startswith("landed")

    @property
    def live(self) -> bool:
        return self.state in ("open", "kept")

    @property
    def checked(self) -> Check | None:
        found = CHECK_CELL.fullmatch(self.check)
        return Check(found[1] or "", found[2] or "", found[3]) if found else None

    @property
    def decided(self) -> Decision | None:
        """The decision on a candidate, if there is one; a `no tree` cell is never one."""
        cell = CARRIED.sub("", self.decision)
        found = DECISION_CELL.fullmatch(cell)
        if not found:
            return None
        tree, base, answer, words, who, day = found.groups()
        return Decision(tree, base, answer, words, who, day, cell)


@dataclass(frozen=True)
class Arc:
    name: str
    fields: dict[str, str]
    rows: dict[str, Row]

    def closure(self, names: list[str]) -> list[Row]:
        """The named intents and what they need, needs first, then in the record's order."""
        out: dict[str, Row] = {}

        def visit(name: str) -> None:
            row = self.rows[name]
            for need in row.needs:
                # A landed need is on main already.
                if not self.rows[need].landed:
                    visit(need)
            out.setdefault(name, row)

        for name in self.rows:
            if name in names:
                visit(name)
        return list(out.values())

    @property
    def open(self) -> list[Row]:
        return [row for row in self.rows.values() if row.state == "open"]


def real_day(text: str) -> bool:
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def check_field(key: str, value: str) -> str | None:
    """What is wrong with one header value, or None."""
    if not value:
        return f"{key} is empty"
    if re.fullmatch(r"<[^>]*>", value):
        return f"{key} still holds the template's text"
    shapes = {
        "Reading": (rf"not measured|\S.* on ({DAY})", "`not measured` or `<value> on <date>`"),
        "Met": ("yes|no", "`yes` or `no`"),
        "Cap": ("[1-9][0-9]*", "a whole number above zero"),
        "Backlog": (rf"not counted|\d+ on ({DAY})(?:, was \d+)?",
                    "`not counted` or `<n> on <date>, was <n>`"),
        "Hold": (r'none|blocked: *\S.*|paused by \S.* until \S.*|closed by \S.*: *".*\w.*"',
                 "`none`, `blocked: <gate>`, `paused by <who> until <date or trigger>` or closed"),
    }  # fmt: skip
    if key in shapes:
        pattern, wanted = shapes[key]
        found = re.fullmatch(pattern, value)
        if not found or "<" in value:
            return f"{key} is `{value}`; it must be {wanted}"
        if found.groups() and found.group(1) and not real_day(found.group(1)):
            return f"{key} names a date that does not exist: {found.group(1)}"
    return None


def check_decision(decision: str, state: str) -> str | None:
    """What is wrong with a Decision cell, or None."""
    if decision == "none":
        return None
    bare = NO_TREE_DECISION.fullmatch(decision)
    if bare and not re.match("kept|dropped|finding", state):
        return (
            "a `no tree` decision is only for a kept, dropped or finding intent; an open one is "
            "decided on a sealed candidate"
        )
    found = bare or DECISION_CELL.fullmatch(CARRIED.sub("", decision))
    if found and real_day(found.groups()[-1]):
        return None
    return (
        f"Decision is `{decision}`; it must be `none`, "
        '`<tree> on <main>: land "<words>" <who>, <date>`, the same with `no` for `land`, or '
        '`no tree: "<words>" <who>, <date>`'
    )


def parse_row(line: str) -> Row:
    cells = [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]
    if len(cells) != len(COLUMNS):
        raise ValueError(f"the row has {len(cells)} cells, not {len(COLUMNS)}")
    for column, cell in zip(COLUMNS, cells, strict=True):
        if not cell:
            raise ValueError(f"{column} is empty; write what is missing in words")
    name, purpose, needs, span, path, state, check, decision = cells
    if not NAME.fullmatch(name):
        raise ValueError(f"`{name}` is not an intent name (lower case, digits and hyphens)")
    if name in RESERVED:
        raise ValueError(f"`{name}` cannot name an intent: arc.py keeps its own folder there")
    base = tip = ""
    if span != "none yet":
        found = re.fullmatch(r"([0-9a-f]{7,40})\.\.([\w./-]+)", span)
        if not found:
            raise ValueError(
                f"Range is {span}; write none yet or <base sha>..<branch>, with no backticks"
            )
        base, tip = found.groups()
    if path != "not chosen" and not re.match(rf"(?:an? )?(?:{'|'.join(PATHS)})\b", path):
        raise ValueError(f"Path is `{path}`; it must be `not chosen` or one of: {', '.join(PATHS)}")
    landed = re.fullmatch(rf"landed ({DAY}) #\d+", state)
    if not (landed and real_day(landed.group(1))) and not re.fullmatch(
        r"open|kept|(?:dropped|finding)(?:: .+)?", state
    ):
        raise ValueError(
            f"State is `{state}`; it must be open, kept, dropped, finding or `landed <date> #<pr>`"
        )
    if check != "not run" and not CHECK_CELL.fullmatch(check):
        raise ValueError(
            f"Check is `{check}`; it must be `not run`, `<tree> on <main>: <what was found>` or "
            "`no tree: <what was found>`"
        )
    problem = check_decision(decision, state)
    if problem:
        raise ValueError(problem)
    wanted = () if needs == "-" else tuple(n.strip() for n in needs.split(","))
    return Row(name, purpose, wanted, base, tip, path, state, check, decision)


def parse_record(name: str, text: str) -> Arc:
    """Read a record. A line that fits no known shape is an error, or an intent could vanish."""
    fields: dict[str, str] = {}
    rows: dict[str, Row] = {}
    lines_of: dict[str, int] = {}
    title = False
    table = 0  # 0 before the header row, 1 before the rule, 2 in the rows

    def bad(number: int, message: str) -> NoReturn:
        raise ArcError(f"{name}: line {number}: {message}")

    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        field = re.fullmatch(r"- \*\*([^*:]+):\*\* *(.*?) *", line)
        if not title:
            title = line.strip() == f"# {name}" or bad(number, f"the title is not `# {name}`")
        elif table == 0 and field and field[1] in FIELDS:
            key, value = field.groups()
            problem = f"{key} is there twice" if key in fields else check_field(key, value)
            if problem:
                bad(number, problem)
            fields[key], lines_of[key] = value, number
        elif not line.lstrip().startswith("|"):
            bad(number, f"not a line this record has: {line}")
        elif table == 0:
            if [c.strip() for c in line.strip().strip("|").split("|")] != COLUMNS:
                bad(number, f"the table's columns must be: {', '.join(COLUMNS)}")
            table = 1
        elif table == 1:
            if not re.fullmatch(r"\|(?: *:?-+:? *\|){8}", line.strip()):
                bad(number, "the line under the table's header must be its rule")
            table = 2
        else:
            try:
                row = parse_row(line)
            except ValueError as error:
                bad(number, str(error))
            if row.name in rows:
                bad(number, f"`{row.name}` is there twice")
            rows[row.name], lines_of[f"|{row.name}"] = row, number
    missing = [key for key in FIELDS if key not in fields]
    if missing or not title or table != 2:
        gone = missing or (["the title"] if not title else ["the table of intents"])
        raise ArcError(f"{name}: the record has no line for: {', '.join(gone)}")
    if fields["Met"] == "yes" and fields["Reading"] == "not measured":
        bad(lines_of["Met"], "Met is yes, and the metric was never measured")
    check_needs(rows, lambda row, words: bad(lines_of[f"|{row.name}"], words))
    return Arc(name, fields, rows)


def check_needs(rows: dict[str, Row], bad: Callable[[Row, str], NoReturn]) -> None:
    for row in rows.values():
        for need in row.needs:
            if need not in rows:
                bad(row, f"`{row.name}` needs `{need}`, which has no row (write - for no needs)")
    for row in rows.values():
        seen: list[str] = []
        waiting = list(row.needs)
        while waiting:
            need = waiting.pop()
            if need == row.name:
                bad(row, f"`{row.name}` needs itself")
            if need not in seen:
                seen.append(need)
                waiting += rows[need].needs
