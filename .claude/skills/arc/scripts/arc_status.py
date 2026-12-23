"""Each arc's state in one of ARC's six words, and everything that is missing or out of date."""

from __future__ import annotations

import re
from datetime import date

from arc_carry import decision_report
from arc_compose import Sealed, compose, seals
from arc_git import Repo, read_arc
from arc_record import DAY, Arc, ArcError, Row, candidate_name, say


def state_of(arc: Arc) -> tuple[str, str]:
    """One of ARC's six words, by a fixed order, and why."""
    fields, hold = arc.fields, arc.fields["Hold"]
    count, cap = len(arc.open), int(fields["Cap"])
    backlog = re.fullmatch(r"(\d+) on \S+, was (\d+)", fields["Backlog"])
    grew = ""
    if backlog and int(backlog[1]) > int(backlog[2]):
        grew = f"the backlog grew from {backlog[2]} to {backlog[1]}"
    if hold.startswith("closed"):
        return "Done", hold
    if fields["Met"] == "yes":
        return "Done", f"the metric is met: {fields['Reading']}"
    if hold.startswith("paused"):
        return "Paused", hold
    if hold.startswith("blocked"):
        return "Blocked", f"it waits for {hold.partition(':')[2].strip()}"
    if not count:
        also = f"; {grew}" if grew else ""
        return "Starved", f"nothing is open and the metric is not met{also}"
    if count >= cap:
        also = f"; also, {grew}" if grew else ""
        return "Clogged", f"it is at the cap: land or drop an intent before starting another{also}"
    if grew:
        return "Clogged", f"{grew}: say so and work it down; new work may still start"
    return "Flowing", "work is open, inside the cap"


def metric_line(arc: Arc) -> str:
    fields = arc.fields
    days = [row.state.split()[1] for row in arc.rows.values() if row.landed]
    if fields["Reading"] == "not measured":
        after = f" since {len(days)} landing{'' if len(days) == 1 else 's'}" if days else ""
        reading = f"NOT MEASURED{after}; read it with {fields['Read by']}"
    else:
        read = fields["Reading"].rpartition(" on ")[2]
        later = sum(day >= read for day in days)
        reading = f"{fields['Reading']}; {later} intent(s) landed on or after that date"
    return (
        f"  Metric: {fields['Metric']}. {reading}. Target {fields['Target']}, met: {fields['Met']}."
    )


def why_stale(repo: Repo, arc: Arc, sealed: Sealed | None, base: str, main: str) -> str:
    """Why a candidate is not the one these intents would make now, or nothing."""
    whole = sealed.base if sealed else repo.sha(base)
    reasons = [repo.moved(whole, main)] if whole and whole != main else []
    if not sealed:
        reasons.append("its sealed commit is not in this repository, so it cannot be compared")
        return " and ".join(reasons)
    gone = [n for n in sealed.parts if n not in arc.rows or arc.rows[n].state != "open"]
    changed = [
        n for n, p in sealed.parts.items() if n not in gone and repo.tip(arc.rows[n]) != p.tip
    ]
    if changed:
        reasons.append(f"the intent changed: {', '.join(changed)}")
    if gone:
        reasons.append(f"no longer open: {', '.join(gone)}")
    return " and ".join(reasons)


def check_lines(repo: Repo, arc: Arc, row: Row, made: list[Sealed], main: str) -> list[str]:
    check = row.checked
    if not check:
        return ["check: NOT RUN"]
    out = [f"check: {row.check}"]
    if check.tree:
        sealed = next((s for s in made if s.named(check.tree, check.base)), None)
        stale = why_stale(repo, arc, sealed, check.base, main)
        if stale:
            out.append(f"  THIS CHECK IS FOR AN EARLIER CANDIDATE: {stale}.")
    return out


def decision_lines(repo: Repo, arc: Arc, row: Row, made: list[Sealed], main: str) -> list[str]:
    decided = row.decided
    if not decided:
        return ["decision: NONE" if row.decision == "none" else f"decision: {row.decision}"]
    if decided.answer != "land":
        name = candidate_name(decided.tree, decided.base)
        said = f'"{decided.words}" {decided.who}, {decided.day}'
        return [f"decision: THE OWNER SAID NO to {name}: {said}"]
    out = [f"decision: {row.decision}"]
    sealed = next((s for s in made if s.named(decided.tree, decided.base)), None)
    stale = why_stale(repo, arc, sealed, decided.base, main)
    newest = next((s for s in made if row.name in s.parts), None)
    if newest and row.decision == f"{decided.cell} carried to {newest.name}":
        # Recorded already. Only a carry that no longer holds makes the decision an earlier one.
        report = decision_report(repo, arc, row, newest)
        if "decision carries over" in report[0] and not why_stale(
            repo, arc, newest, newest.base, main
        ):
            return [*out, *(f"  {line}" for line in report)]
    if stale:
        out.append(f"  THIS DECISION IS FOR AN EARLIER CANDIDATE: {stale}.")
    if newest and not newest.named(decided.tree, decided.base):
        out += [f"  {line}" for line in decision_report(repo, arc, row, newest)]
    elif stale:
        out.append("  Build and seal a new candidate; the seal says whether it carries over.")
    return out


def newest_line(repo: Repo, arc: Arc, row: Row, made: list[Sealed], main: str) -> list[str]:
    newest = next((s for s in made if row.name in s.parts), None)
    cells = [c for c in (row.checked, row.decided) if c and c.tree]
    if not newest or (cells and all(newest.named(c.tree, c.base) for c in cells)):
        return []
    stale = why_stale(repo, arc, newest, newest.base, main)
    return [f"newest sealed candidate: {newest.name}{f' ({stale})' if stale else ''}"]


def status_one(repo: Repo, arc: Arc, main: str) -> None:
    fields = arc.fields
    word, why = state_of(arc)
    say(f"{arc.name}: {word}")
    say(f"  Why: {why}.")
    purpose = fields["Purpose"].rstrip(".")
    say(f"  Purpose: {purpose}. Owner: {fields['Owner']}. Rhythm: {fields['Rhythm']}.")
    say(metric_line(arc))
    until = re.search(rf"until ({DAY})", fields["Hold"])
    if word == "Paused" and until and until.group(1) <= date.today().isoformat():
        say(f"  The hold was until {until.group(1)}, and that date has come.")
    say(f"  Open: {len(arc.open)} of {fields['Cap']}. Next landing: {fields['Next landing']}. "
        f"Backlog: {fields['Backlog']}.")  # fmt: skip
    if not arc.rows:
        say("  No intent is stated.")
    made = seals(repo, arc.name)
    out = compose(repo, arc, [r.name for r in arc.open if repo.tip(r)], main).out
    for row in filter(lambda r: r.live, arc.rows.values()):
        needs = f", needs {', '.join(row.needs)}" if row.needs else ""
        say(f"  {row.name} ({row.state}{needs}): {row.purpose}")
        line = "no commits yet" if not row.tip else f"line {row.tip}"
        if row.tip and not repo.tip(row):
            line += ", WHICH IS NOT IN THIS REPOSITORY"
        say(f"    {line}; path {row.path}")
        for text in (
            *([f"CANNOT JOIN: {out[row.name]}."] if row.name in out else []),
            *newest_line(repo, arc, row, made, main),
            *check_lines(repo, arc, row, made, main),
            *decision_lines(repo, arc, row, made, main),
        ):
            say(f"    {text}")
    settled = [f"{r.name} {r.state}" for r in arc.rows.values() if not r.live]
    if settled:
        say(f"  Settled: {'; '.join(settled)}.")


def status(repo: Repo, names: list[str]) -> int:
    main = repo.fetch_main(needed=False)
    seat = repo.home / "arcs"
    if not names:
        listed = repo.run("ls-tree", "--name-only", "arcs").stdout.splitlines()
        found = {*listed, *(p.name for p in seat.glob("*.md"))}
        names = sorted(n.removesuffix(".md") for n in found if n.endswith(".md"))
    if not names:
        say("There is no arc: no record on the branch `arcs`.")
        return 0
    code = 0
    for name in names:
        try:
            arc = read_arc(repo, name)
            with repo.scratch_objects():
                status_one(repo, arc, main)
        except ArcError as error:
            say(f"NOT READ. {error}")
            code = 2
    if (seat / ".git").exists() and repo.git("status", "--porcelain", cwd=seat):
        say("arcs/ holds changes that are not committed, so other worktrees read older rows.")
    return code
