"""Compose intents on main: where each one's own lines start, what joins, and what cannot."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from arc_git import BUILT, DERIVED, Repo
from arc_record import Arc, ArcError, Row, candidate_name

if TYPE_CHECKING:
    from collections.abc import Iterable

TRAILER = "Arc-Intent"


class Unfit(Exception):  # noqa: N818 - a reason to leave one intent out, not a failure
    """Why an intent cannot join."""


@dataclass(frozen=True)
class Part:
    """An intent as it was composed: its tip, and where its own lines start."""

    tip: str
    base: str


@dataclass(frozen=True)
class Sealed:
    """A commit that `candidate --seal` made."""

    commit: str
    tree: str
    base: str
    parts: dict[str, Part]

    @property
    def name(self) -> str:
        return candidate_name(self.tree, self.base)

    def named(self, tree: str, base: str) -> bool:
        return bool(tree and base) and self.tree.startswith(tree) and self.base.startswith(base)


@dataclass
class Composition:
    main: str
    tree: str
    parts: dict[str, Part] = field(default_factory=dict)
    out: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def read_seals(repo: Repo, arc: str, *range_: str) -> list[Sealed]:
    form = f"%H%x00%T%x00%P%x00%(trailers:key={TRAILER},valueonly,separator=%x2C)"
    found = []
    for line in repo.git("log", f"--format={form}", *range_).splitlines():
        commit, tree, parents, values = line.split("\0")
        words = [value.split() for value in values.split(",") if value]
        parts = {w[0].partition("/")[2]: Part(*w[1:]) for w in words if len(w) == 3}
        ours = all(w[0].startswith(f"{arc}/") for w in words)
        if parents and parts and ours and len(parts) == len(words):
            found.append(Sealed(commit, tree, parents.split()[0], parts))
    return found


def seals(repo: Repo, arc: str) -> list[Sealed]:
    """Every sealed candidate on the arc's pull request branches, the newest first."""
    refs = [f"refs/heads/land/{arc}/", f"refs/remotes/origin/land/{arc}/"]
    heads = repo.git("for-each-ref", "--format=%(objectname)", *refs).split()
    if not heads:
        return []
    return read_seals(repo, arc, "--date-order", *heads, "--not", "refs/remotes/origin/main")


def seal_at(repo: Repo, arc: str, commit: str) -> Sealed | None:
    """The sealed candidate that this very commit is, or None."""
    return next(iter(read_seals(repo, arc, "-1", commit)), None) if repo.sha(commit) else None


# Where an intent's own lines start


def tips_of(repo: Repo, arc: Arc, name: str) -> list[str]:
    """The intent's tip now, and each tip it was sealed with, which outlives its branch."""
    known = [s.parts[name].tip for s in seals(repo, arc.name) if name in s.parts]
    return [t for t in dict.fromkeys([repo.tip(arc.rows[name]), *known]) if t and repo.sha(t)]


def whose(repo: Repo, arc: Arc, row: Row, commit: str, main: str) -> str:
    """The rows, in any state, that hold unlanded commits this commit also holds."""
    names = []
    for other in arc.rows.values():
        for tip in tips_of(repo, arc, other.name) if other is not row else []:
            shared = repo.fork(commit, tip)
            if shared and not repo.holds(main, shared):
                names.append(f"{other.name} ({other.state})")
                break
    return ", ".join(names) or "no row that is here (a branch that was deleted or rewritten)"


def listed(repo: Repo, *range_: str) -> str:
    lines = repo.git("log", "--format=%h %s", *range_).splitlines()
    more = f" and {len(lines) - 5} more" if len(lines) > 5 else ""
    return "; ".join(lines[:5]) + more


def base_of(repo: Repo, arc: Arc, row: Row, main: str) -> str:
    """Where the intent's own lines start, or Unfit.

    A need that landed by squash shares no history with main, so Git's own merge base would bring
    the need's lines back as this intent's. The recorded base holds until the line takes in a main
    that base does not contain; from then on a change main took back would return with it.

    The recorded base decides whose lines enter, so it is not taken on trust. Too early, it brings
    another intent's work in; too late, it drops this intent's own. Both were silent.
    """
    tip, base, short = repo.tip(row), repo.sha(row.base), row.base[:12]
    fork = repo.fork(main, tip)
    if not fork:
        raise Unfit("its line shares no history with main")
    if not base:
        raise Unfit(f"its recorded base {short} is not in this repository")
    start, later = base, not repo.holds(base, fork)
    if repo.holds(main, base):
        start = fork
    elif not row.needs:
        raise Unfit(
            f"its recorded base {short} is not on main and it names no need. That base holds "
            f"commits of {whose(repo, arc, row, base, main)}: {listed(repo, f'{main}..{base}')}. "
            "Name the need, or take those commits off this line"
        )
    elif not repo.holds(tip, base):
        raise Unfit(f"its recorded base {short} is not on its line")
    else:
        known = [t for need in row.needs for t in tips_of(repo, arc, need)]
        if not any(repo.holds(t, base) for t in known):
            own = listed(repo, base, "--not", main, *known)
            raise Unfit(
                f"its recorded base {short} is not a commit of {', '.join(row.needs)}. These "
                f"commits before it would be left out: {own}. Set the base to the need's commit "
                "that this line holds"
            )
        start = fork if later else base
    for name in row.needs:
        need = arc.rows[name]
        theirs = repo.tip(need) if need.live else ""
        if not theirs or repo.holds(tip, theirs):
            continue
        # The need's older lines would count as this intent's, and bring back what it withdrew.
        shared = repo.fork(tip, theirs)
        inside = not shared or repo.holds(main, shared) or repo.holds(start, shared)
        if later or not inside:
            raise Unfit(
                f"it holds an earlier state of {name}. Merge the need's tip into this line: "
                f"git merge {need.tip}"
            )
    return start


def unnamed_need(repo: Repo, arc: Arc, row: Row, base: str, main: str) -> str:
    """Another intent whose unlanded commits are on this line though neither names the other."""
    tip = repo.tip(row)
    for other in arc.rows.values():
        theirs = "" if other.landed else repo.tip(other)
        if not theirs or row in arc.closure([other.name]) or other in arc.closure([row.name]):
            continue
        shared = repo.fork(tip, theirs)
        if shared and not repo.holds(main, shared) and not repo.holds(base, shared):
            return f"{other.name} ({other.state})"
    return ""


def taken_back(repo: Repo, arc: Arc, row: Row, part: Part, main: str) -> list[str]:
    """Landed needs whose lines count as this intent's own, and are no longer on main as they were.

    A range holds one base, so with two needs only one of them can be before it. While main still
    has the other's lines they merge to nothing; once main took them back, this returns them.
    """
    notes = []
    for name in row.needs:
        for tip in tips_of(repo, arc, name) if arc.rows[name].landed else []:
            shared = repo.fork(part.tip, tip)
            if not shared or repo.holds(main, shared) or repo.holds(part.base, shared):
                continue
            theirs = Part(shared, repo.fork(main, shared))
            if all(recompose(repo, [theirs], at) != repo.sha(at, "tree")
                   for at in (part.base, main)):  # fmt: skip
                paths = ", ".join(repo.names(theirs.base, theirs.tip))
                notes.append(
                    f"{row.name} holds the commits of {name}, which landed, and main has since "
                    f"changed or taken back some of those lines. They count as {row.name}'s own "
                    f"here, so compare these files with main: {paths}."
                )
                break
    return notes


# Merging


def merge(repo: Repo, onto: str, part: Part, main: str) -> tuple[str, list[str]]:
    """The tree with this part added, or the paths that conflict."""
    done = repo.run("merge-tree", "--write-tree", "-z", "--name-only", "--no-messages",
                    f"--merge-base={repo.normal(part.base, main)}", onto,
                    repo.normal(part.tip, main))  # fmt: skip
    lines = done.stdout.rstrip("\0").split("\0")
    if done.returncode == 0 and len(lines) == 1:
        return lines[0], []
    # On a conflict Git still prints a tree, full of markers: never hand it on as a candidate.
    if done.returncode == 1 and len(lines) > 1:
        return "", lines[1:]
    raise ArcError(f"git merge-tree failed: {done.stderr.strip()[-400:]}")


def recompose(repo: Repo, parts: Iterable[Part], main: str) -> str:
    """The tree these parts make on this main, or nothing when they conflict."""
    tree = repo.sha(main, "tree")
    for part in parts:
        tree = merge(repo, tree, part, main)[0] if tree else ""
    return tree


def conflict(
    repo: Repo, arc: Arc, row: Row, part: Part, done: Composition, paths: list[str]
) -> str:
    """Who this intent conflicts with, every one of them, and the ways to repair it."""

    def clash(names: set[str]) -> set[str]:
        tree = recompose(repo, [p for n, p in done.parts.items() if n in names], done.main)
        return set(merge(repo, tree, part, done.main)[1]) if tree else set()

    needed = {r.name for r in arc.closure([row.name]) if r is not row}
    where = ", ".join(paths)
    if clash(needed):
        also = f" or its need {', '.join(sorted(needed))}" if needed else ""
        return (
            f"CONFLICT with main itself{also} in {where}. Repair {row.name} on its own line, as in "
            "cards/git.md, and run this again"
        )
    others = []
    for name, theirs in done.parts.items():
        found = clash({*needed, *(r.name for r in arc.closure([name]))})
        own = repo.names(repo.normal(theirs.base, done.main), repo.normal(theirs.tip, done.main))
        # A dependent conflicts by itself only where its own lines are.
        if name not in needed and found & set(own):
            others.append(name)
    who = ", ".join(others) or f"{', '.join(done.parts)} together"
    return (
        f"CONFLICT with {who} in {where}. Repair {row.name} on its own line, in one of two ways: "
        "(a) take the colliding edit off this line, which keeps them independent; or "
        f"(b) merge {who} into this line, then change its Needs and Range, after which "
        f"{row.name} can no longer land before {who}. cards/git.md has the commands"
    )


def compose(repo: Repo, arc: Arc, names: list[str], main: str) -> Composition:
    """Main plus these intents and what they need. One that cannot join is left out, with why."""
    done = Composition(main, repo.sha(main, "tree"))
    for row in arc.closure(names):
        try:
            join(repo, arc, row, done)
        except Unfit as why:
            done.out[row.name] = str(why)
    return done


def case_twins(repo: Repo, tree: str, part: Part) -> list[str]:
    """Two paths that are one file on macOS and Windows, so no worktree there can hold the tree."""
    own = {path.casefold() for path in repo.names(part.base, part.tip)}
    every = repo.git("ls-tree", "-r", "-z", "--name-only", tree).rstrip("\0").split("\0")
    alike = sorted(path for path in every if path.casefold() in own)
    folded = [path.casefold() for path in alike]
    return [path for path in alike if folded.count(path.casefold()) > 1]


def join(repo: Repo, arc: Arc, row: Row, done: Composition) -> None:
    lacking = [n for n in row.needs if n not in done.parts and not arc.rows[n].landed]
    if not row.live:
        raise Unfit(f"its state is `{row.state}`")
    if lacking:
        raise Unfit(f"it needs {', '.join(lacking)}, which is not in")
    if not row.tip:
        raise Unfit("it has no commits yet")
    if not repo.tip(row):
        raise Unfit(f"its branch {row.tip} is not in this repository")
    part = Part(repo.tip(row), base_of(repo, arc, row, done.main))
    shared = unnamed_need(repo, arc, row, part.base, done.main)
    if shared:
        raise Unfit(
            f"its line and {shared}'s share commits that are not on main, and neither names the "
            "other in Needs"
        )
    tree, paths = merge(repo, done.tree, part, done.main)
    if paths:
        raise Unfit(conflict(repo, arc, row, part, done, paths))
    twins = case_twins(repo, tree, part)
    if twins:
        raise Unfit(f"{' and '.join(twins)} differ only by case, so this disk cannot hold both")
    done.notes += taken_back(repo, arc, row, part, done.main)
    if tree == done.tree:
        done.notes.append(f"{row.name} changes nothing on this main.")
    done.tree, done.parts[row.name] = tree, part
    for path in repo.names(part.base, part.tip):
        if path in BUILT or (
            path in DERIVED
            and repo.derived_part(part.base, path) != repo.derived_part(part.tip, path)
        ):
            done.notes.append(
                f"{row.name} carries a derived edit in {path}. It was ignored; take it off the "
                "intent's line."
            )
