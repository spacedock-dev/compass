"""Does a person's decision on an earlier candidate carry over to a new one?

The owner's ruling of 2026-12-23, this repository's exception to ARC: it does when only main moved
and no source file overlaps. A wrong yes lands something nobody chose, so every doubt is a no. It
is always judged from the candidate the person decided on, and only the decision carries: the
check must name the new candidate itself.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

from arc_compose import Part, Sealed, recompose, seals
from arc_git import BUILT, DERIVED, PARTLY, Repo
from arc_record import Arc, ArcError, Decision, Row, candidate_name


@dataclass
class Carry:
    why_not: str = ""
    lines: list[str] = field(default_factory=list)


def own_change(repo: Repo, part: Part, main: str) -> bytes:
    """The intent's own source diff, byte for byte, without where each hunk sits.

    `git patch-id` will not do: it ignores whitespace, and an indent decides what Python runs.
    """
    diff = repo.raw(
        *("diff-tree", "-r", "-p", "-U3", "--binary", "--full-index", "--no-renames"),
        *("--no-ext-diff", "--no-textconv", "--no-color", "--diff-algorithm=myers"),
        *(repo.normal(part.base, main), repo.normal(part.tip, main)),
    )
    if diff.returncode:
        raise ArcError("an intent's own diff could not be read")
    hunks = re.sub(rb"(?m)^@@ -\d+(,\d+)? \+\d+(,\d+)? @@.*$", rb"@@ \1 \2 @@", diff.stdout)
    return re.sub(rb"(?m)^index [0-9a-f]+\.\.[0-9a-f]+", b"index", hunks)


def written(repo: Repo, sealed: Sealed, path: str) -> list[str]:
    """The lines of a derived part that a person or an agent wrote for this candidate."""
    old, new = (repo.derived_part(at, path) or b"" for at in (sealed.base, sealed.tree))
    before, after = (x.decode("utf-8", "replace").splitlines() for x in (old, new))
    marked = difflib.ndiff(before, after)
    return [line for line in marked if line.startswith(("+ ", "- "))]


def written_report(repo: Repo, sealed: Sealed) -> list[str]:
    out = []
    for path in PARTLY:
        lines = written(repo, sealed, path)
        if lines:
            out += [f"written by hand in {path}:", *(f"  {x}" for x in lines)]
    return out


def carry(repo: Repo, arc: Arc, decided: Decision, new: Sealed) -> Carry:
    """Whether this decision covers `new`, worked out again from Git each time it is asked."""
    try:
        return judged(repo, arc, decided, new)
    except (ArcError, UnicodeError) as error:
        return Carry(f"it could not be compared: {error}")


def judged(repo: Repo, arc: Arc, decided: Decision, new: Sealed) -> Carry:
    if decided.answer != "land":
        return Carry("the owner said no, and a no carries nowhere")
    name = candidate_name(decided.tree, decided.base)
    found = [s for s in seals(repo, arc.name) if s.named(decided.tree, decided.base)]
    if not found:
        return Carry(f"the candidate that was decided on, {name}, is not in this repository")
    old = found[0]
    if any(s.parts != old.parts for s in found):
        return Carry(f"more than one candidate is named {name}")
    if set(old.parts) != set(new.parts):
        return Carry(f"it was for {', '.join(old.parts)}, and this holds {', '.join(new.parts)}")
    if old.base == new.base:
        return Carry("main did not move, so what differs is in the candidate itself")
    if not repo.holds(new.base, old.base):
        return Carry(f"{new.base[:12]} does not come after {old.base[:12]} on main")
    for sealed in (old, new):
        if recompose(repo, sealed.parts.values(), sealed.base) != repo.normal(
            sealed.tree, sealed.base
        ):
            return Carry(f"{sealed.name} holds source that its intents do not make")
    return compared(repo, old, new)


def compared(repo: Repo, old: Sealed, new: Sealed) -> Carry:
    at = new.base
    old_base, old_tree, new_base, new_tree = (
        repo.normal(x, at) for x in (old.base, old.tree, new.base, new.tree)
    )
    theirs = repo.entries(old_base, new_base)
    then, now = repo.entries(old_base, old_tree), repo.entries(new_base, new_tree)
    shared = sorted(theirs.keys() & (then.keys() | now.keys()))
    if shared:
        return Carry(f"main changed files this candidate changes: {', '.join(shared)}")
    changed = [
        n for n, part in new.parts.items()
        if own_change(repo, old.parts[n], at) != own_change(repo, part, at)
    ]  # fmt: skip
    if changed:
        return Carry(f"the intent changed: {', '.join(changed)}")
    # With no file in common this is every byte the candidate brings, so it also settles where
    # each hunk landed, which the intents' own diffs leave open.
    if then != now:
        paths = sorted(p for p in then.keys() | now.keys() if then.get(p) != now.get(p))
        return Carry(f"the candidate's own files differ: {', '.join(paths)}")
    raw = repo.entries(old.base, new.base)
    ours = repo.entries(old.base, old.tree).keys() | repo.entries(new.base, new.tree).keys()
    ignored = [path for path in raw if path in ours]
    if not set(ignored) <= set(DERIVED):
        return Carry(f"main changed files this candidate changes: {', '.join(ignored)}")
    moved = repo.moved(old.base, new.base)
    said = f"ignored generated files: {', '.join(ignored) or 'none'}"
    lines = [f"decision carries over: {moved}, no shared source files; {said}"]
    if repo.blob(old.tree, BUILT[0]) != repo.blob(new.tree, BUILT[0]):
        if BUILT[0] not in raw:
            return Carry("the built page differs, and main did not change the page")
        lines.append("the built page also differs because main changed the page")
    before, after = written_report(repo, old), written_report(repo, new)
    if before != after:
        lines += [f"for {old.name}, {x}" if x.startswith("written") else x for x in before]
        lines += [f"for {new.name}, {x}" if x.startswith("written") else x for x in after]
    return Carry(lines=lines)


def decision_report(repo: Repo, arc: Arc, row: Row, new: Sealed) -> list[str]:
    """What this row's decision says about a candidate, and the text for its cell if it carries."""
    decided = row.decided
    if not decided:
        return [f"{row.name}: needs a decision; the record says: {row.decision}"]
    if new.named(decided.tree, decided.base):
        answer = "decided" if decided.answer == "land" else "THE OWNER SAID NO"
        return [f'{row.name}: {answer} on this candidate: "{decided.words}" {decided.who}']
    found = carry(repo, arc, decided, new)
    if found.why_not:
        return [f"{row.name}: needs a new decision: {found.why_not}"]
    cell = f"{decided.cell} carried to {new.name}"
    return [
        *(f"{row.name}: {found.lines[0]}", *found.lines[1:]),
        *([] if row.decision == cell else [f"Decision cell for {row.name}: {cell}"]),
    ]
