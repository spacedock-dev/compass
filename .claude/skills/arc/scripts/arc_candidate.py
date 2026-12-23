"""Build one candidate, seal it into a commit, and serve what was sealed."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from arc_board import Board, Tree, attempt
from arc_carry import decision_report, own_change, written_report
from arc_compose import TRAILER, Composition, Part, Sealed, compose, seal_at
from arc_git import BUILT, PARTLY, Repo, read_arc
from arc_record import NAME, Arc, ArcError, say

if TYPE_CHECKING:
    import argparse

STAMPS = (sys.executable, "-B", "scripts/codex_parser_stamp.py")
PAGE_BOUND = ("node", "--test", "frontend/build/page-size.test.mjs")


def named(arc: Arc, names: list[str]) -> list[str]:
    for name in names:
        if name not in arc.rows:
            raise ArcError(f"{arc.name} has no intent `{name}`")
    return names


def report_parts(arc: Arc, done: Composition) -> None:
    for name, part in done.parts.items():
        say(f"  in:  {name} at {part.tip[:12]}: {arc.rows[name].purpose}")
    for name, why in done.out.items():
        say(f"  OUT: {name}: {why}.")
    for note in done.notes:
        say(f"  note: {note}")


def compose_candidate(repo: Repo, arc: Arc, names: list[str], main: str) -> Composition:
    """Only these intents and what they need, or a refusal: a candidate never leaves one out."""
    for row in arc.closure(named(arc, names)):
        if row.state == "kept":
            raise ArcError(f"{row.name} is kept and does not land, so nothing that needs it can", 1)
    done = compose(repo, arc, names, main)
    if done.out:
        report_parts(arc, done)
        raise ArcError("no candidate: an intent it must hold could not join", 3)
    if done.tree == repo.sha(main, "tree"):
        raise ArcError("no candidate: these intents change nothing on this main", 1)
    return done


def derived_work(tree: Tree) -> bool:
    """Say which derived work is still to write by hand; is the page inside its bound?"""
    fits = True
    for label, command in (("parser stamps", STAMPS), ("page-size bound", PAGE_BOUND)):
        code, text = attempt(command, tree.path)
        if code == 0:
            say(f"  {label}: current")
            continue
        fits = fits and command != PAGE_BOUND
        say(f"  {label}: STILL TO WRITE BY HAND; {command[-1]} exit {code}")
        useful = re.compile(r"needs-entry|refused|missing|over the|entries needed|No such")
        for line in list(filter(useful.search, text.splitlines()))[:6]:
            say(f"      {line.strip()}")
        if command == STAMPS:
            say("      A stale stamp does not stop the seal: docs/abstention/README.md says when a "
                "change ships without one.")  # fmt: skip
    return fits


def candidate(repo: Repo, args: argparse.Namespace) -> int:
    tree = Tree(repo, args.arc, "candidate")
    board = Board(tree)
    if args.stop:
        return board.stop_and_say()
    if not args.intents:
        raise ArcError("name the intents the candidate holds")
    arc = read_arc(repo, args.arc)
    name = args.name or "-".join(args.intents)
    if not NAME.fullmatch(name):
        raise ArcError(f"`{name}` is not a branch name for a landing; pass --name")
    if args.serve:
        return serve(repo, arc, board, args, name)
    main = repo.fetch_main()
    if args.seal:
        return seal(repo, arc, tree, args, name, main)
    done = compose_candidate(repo, arc, args.intents, main)
    port, shows = board.running()
    tree.ensure(main)
    tree.fill(done)
    tree.build()
    say(f"Candidate worktree, not sealed: {tree.path}, on main {main[:12]}")
    report_parts(arc, done)
    derived_work(tree)
    if port:
        say(f"  The board on port {port} still shows the earlier candidate {shows}.")
    say("  Write derived work there and nothing else, then run this with --seal -F <message>.")
    say("  It has no name until it is sealed.")
    return 0


def serve(repo: Repo, arc: Arc, board: Board, args: argparse.Namespace, name: str) -> int:
    """The sealed candidate, running: what the person is asked about, and nothing near it."""
    sealed = seal_at(repo, arc.name, f"refs/heads/land/{arc.name}/{name}")
    if not sealed:
        raise ArcError(f"there is no sealed candidate on land/{arc.name}/{name}", 1)
    if set(args.intents) - set(sealed.parts):
        raise ArcError(f"land/{arc.name}/{name} holds {', '.join(sealed.parts)}; pass --name", 1)
    tree = board.tree
    if not tree.path.exists() or repo.snapshot(tree.path) != sealed.tree:
        raise ArcError(
            f"{tree.path} does not hold the sealed candidate {sealed.name}; build and seal it "
            "again first",
            1,
        )
    board.usable(args.port)
    say(f"Candidate {sealed.name}")
    board.replace(args.port, sealed.name)
    say(f"  Stop it with: candidate {arc.name} --stop")
    say(f"  It holds: {', '.join(sealed.parts)}.")
    main = repo.fetch_main(needed=False)
    if main != sealed.base:
        say(f"  {repo.moved(sealed.base, main)} since, so this can no longer land as it is.")
    return 0


def message_file(args: argparse.Namespace) -> Path:
    if not args.message:
        raise ArcError("--seal needs -F <message file>")
    message = Path(args.message).resolve()
    if not message.is_file():
        raise ArcError(f"there is no message file {message}")
    if re.search(rf"(?im)^{TRAILER}:", message.read_text(encoding="utf-8")):
        raise ArcError(f"the message has a line `{TRAILER}:`; only arc.py writes those")
    return message


def seal(repo: Repo, arc: Arc, tree: Tree, args: argparse.Namespace, name: str, main: str) -> int:
    message = message_file(args)
    note = tree.note if tree.path.exists() else {}
    if not note.get("composed"):
        raise ArcError("no candidate was built here; run this without --seal first", 1)
    if note["main"] != main:
        raise ArcError(
            f"{repo.moved(note['main'], main)} since this was built; run it without --seal again",
            1,
        )
    done = compose_candidate(repo, arc, args.intents, main)
    if not tree.holds(done):
        raise ArcError("an intent changed since this was built; run it without --seal again", 1)
    branch = f"refs/heads/land/{arc.name}/{name}"
    pushed = repo.sha(branch.replace("refs/heads", "refs/remotes/origin"))
    head = repo.sha(branch)
    before = seal_at(repo, arc.name, head or pushed)
    if before and not args.name:
        same_landing(arc, before, args.intents, done, name)
    # Again, so that an edit to the built page cannot pass as a build.
    tree.build()
    edits = tree.hand_edits()
    if edits:
        raise ArcError(
            f"these are not derived content, and differ from the intents: {', '.join(edits)}. "
            "Make the change on the intent's own line", 1,
        )  # fmt: skip
    if not derived_work(tree):
        raise ArcError(
            "not sealed: the page is over its bound. Write the growth sentence and the bound in "
            f"{tree.path / PARTLY[-1]}, then seal again",
            1,
        )
    whole = repo.snapshot(tree.path)
    if before and head and (before.tree, before.base, before.parts) == (whole, main, done.parts):
        say(f"Candidate {before.name}: the same as before, at {head[:12]}.")
        sealed = before
    else:
        commit = commit_candidate(repo, tree.path, whole, [head, pushed], done, arc.name, message)
        repo.git("update-ref", branch, commit, head or "0" * 40)
        sealed = Sealed(commit, whole, main, done.parts)
        report_seal(repo, arc, tree, sealed, done, name)
        if before:
            since_earlier(repo, before, sealed)
    say("  The check must name this candidate: run the path's checks on it.")
    for part in sealed.parts:
        for line in decision_report(repo, arc, arc.rows[part], sealed):
            say(f"  {line}")
    return 0


def same_landing(arc: Arc, before: Sealed, asked: list[str], done: Composition, name: str) -> None:
    """`a-b c` and `a b-c` would share a branch by default, and with it a pull request."""
    gone = [n for n in before.parts
            if n not in done.parts and not (n in arc.rows and arc.rows[n].landed)]  # fmt: skip
    if gone or set(asked) - set(before.parts):
        raise ArcError(
            f"land/{arc.name}/{name} already holds other intents: {', '.join(before.parts)}. Pass "
            "--name, with that name to go on there or a new one for another landing",
            1,
        )


def report_seal(
    repo: Repo, arc: Arc, tree: Tree, sealed: Sealed, done: Composition, name: str
) -> None:
    main, commit = sealed.base, sealed.commit
    say(f"Candidate {sealed.name}")
    say(f"  tree {sealed.tree}, main {main}")
    say(f"  commit {commit[:12]} on land/{arc.name}/{name}, not pushed")
    report_parts(arc, done)
    say(f"  against main: {repo.git('diff', '--shortstat', main, commit)}")
    for path in repo.names(main, commit):
        say(f"    {path}{' (built)' if path in BUILT else ' (partly derived)' * (path in PARTLY)}")
    for line in written_report(repo, sealed):
        say(f"  {line}")
    lanes(repo, tree.path, main, commit)


def commit_candidate(
    repo: Repo, where: Path, whole: str, earlier: list[str], done: Composition, arc: str,
    message: Path,
) -> str:  # fmt: skip
    """One commit, with the hooks and a sign-off, whose tree is the candidate.

    Its parents are main, the pull request branch's earlier commits, so that a push never needs
    force, and the intents' tips, so that each line stays reachable.
    """
    main = done.main
    repo.git("update-ref", "--no-deref", "HEAD", main, cwd=where)
    repo.git("read-tree", main, cwd=where)
    tips = [part.tip for part in done.parts.values()]
    others = [c for c in dict.fromkeys([*earlier, *tips]) if c and not repo.holds(main, c)]
    if others:
        # `-s ours` never fast-forwards, so main stays the first parent.
        merged = repo.run("-c", "merge.autoStash=false", "merge", "-q", "--no-commit",
                          "-s", "ours", *others, cwd=where)  # fmt: skip
        # The worktree already differs from main, which `-s ours` leaves alone.
        if merged.returncode:
            raise ArcError(f"the candidate's parents could not be set: {merged.stderr.strip()}")
    try:
        repo.git("read-tree", whole, cwd=where)
        trailers = [
            x for n, part in done.parts.items()
            for x in ("--trailer", f"{TRAILER}: {arc}/{n} {part.tip} {part.base}")
        ]  # fmt: skip
        repo.git("commit", "-q", "-s", "-F", str(message), *trailers, cwd=where)
    except ArcError:
        repo.run("merge", "--quit", cwd=where)
        raise
    commit = repo.git("rev-parse", "HEAD", cwd=where)
    made = seal_at(repo, arc, commit)
    if not made or (made.tree, made.base, made.parts) != (whole, main, done.parts):
        raise ArcError(f"commit {commit[:12]} is not the candidate; a hook may have changed it")
    return commit


def lanes(repo: Repo, where: Path, main: str, commit: str) -> None:
    done = subprocess.run(
        [sys.executable, "-B", "scripts/ci_scope.py", "--event", "pull_request", "--base", main,
         "--head", commit],
        cwd=where, capture_output=True, text=True, check=False,
        env={k: v for k, v in repo.env.items() if k != "GITHUB_OUTPUT"},
    )  # fmt: skip
    if done.returncode:
        say(f"  CI lanes: NOT READ, scripts/ci_scope.py exit {done.returncode}")
        return
    on = [x.partition("=")[0] for x in done.stdout.splitlines() if x.endswith("=true")]
    say(f"  CI lanes it turns on: {', '.join(on) or 'none'}")


def since_earlier(repo: Repo, before: Sealed, now: Sealed) -> None:
    say(f"  Since the earlier candidate {before.name}:")
    if before.base == now.base:
        say("    main did not move")
    else:
        shared = sorted(
            set(repo.names(before.base, now.base)) & set(repo.names(now.base, now.tree))
        )
        say(f"    {repo.moved(before.base, now.base)}; files both touch: "
            f"{', '.join(shared) or 'none'}")  # fmt: skip
    for name in dict.fromkeys([*before.parts, *now.parts]):
        if name not in before.parts or name not in now.parts:
            say(f"    {name}: {'added' if name in now.parts else 'no longer in it'}")
            continue
        say(f"    {name}: {own_lines(repo, before.parts[name], now.parts[name], now.base)}")


def own_lines(repo: Repo, then: Part, now: Part, main: str) -> str:
    try:
        same = own_change(repo, then, main) == own_change(repo, now, main)
    except ArcError as error:
        return f"its own lines could not be compared: {error}"
    return f"its own lines are {'identical' if same else 'CHANGED'}"
