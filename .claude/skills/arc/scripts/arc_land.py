"""Guard a landing: refuse it, or queue it once and compare whatever the queue builds."""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
from typing import TYPE_CHECKING, Any, NoReturn, TextIO

from arc_carry import carry
from arc_compose import Sealed, seal_at
from arc_git import Repo, read_arc
from arc_record import Arc, ArcError, Row, candidate_name, say

if TYPE_CHECKING:
    import argparse

LOST_AFTER = 5
# Its own name, so that a test can replace this wait and not the one inside subprocess.
pause = time.sleep
WAIT_POLLS = 40
# Windows has no SIGHUP or SIGQUIT.
SIGNALS = [
    getattr(signal, n) for n in ("SIGINT", "SIGTERM", "SIGHUP", "SIGQUIT") if hasattr(signal, n)
]
# GitHub's words for a pull request that can merge now. UNKNOWN means it has not worked it out.
READY = ("CLEAN", "HAS_HOOKS", "UNSTABLE")
BAD_CHECK = re.compile(r"\b(?:no-go|failed)\b", re.IGNORECASE)
PR_QUERY = """query($owner:String!,$repo:String!,$pr:Int!){repository(owner:$owner,name:$repo){
mergeQueue(branch:"main"){entries(first:20){totalCount nodes{pullRequest{number}}}}
pullRequest(number:$pr){id state isDraft headRefOid headRefName baseRefName mergeStateStatus
autoMergeRequest{enabledAt} reviewThreads(first:100){totalCount nodes{isResolved}}
mergeCommit{oid tree{oid} parents(first:1){nodes{oid}}}
mergeQueueEntry{state headCommit{oid tree{oid} parents(first:1){nodes{oid}}}}}}}"""
DEQUEUE = "mutation($id:ID!){dequeuePullRequest(input:{id:$id}){mergeQueueEntry{id}}}"


def gh(repo: Repo, *args: str, ok: tuple[int, ...] = (0,)) -> str:
    what = f"gh {' '.join(args[:2])}"
    try:
        done = subprocess.run(["gh", *args], cwd=repo.root, capture_output=True, text=True,
                              check=False, timeout=120)  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as error:
        why = "no answer in 120 s" if isinstance(error, subprocess.TimeoutExpired) else str(error)
        raise ArcError(f"{what} did not run: {why}") from error
    if done.returncode not in ok:
        # gh can repeat the whole query in its error, which buries the reason.
        said = done.stderr
        for query in (PR_QUERY, DEQUEUE):
            said = said.replace(query, "<query>")
        raise ArcError(f"{what} failed: {said.strip()[-300:] or f'exit {done.returncode}'}")
    return done.stdout


def read_json(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError as error:
        raise ArcError("gh answered with something that is not JSON") from error


def read_checks(repo: Repo, pr: int, *only: str) -> list[dict[str, str]]:
    # Exit 1 (a check failed) and 8 (one is pending) still print the rows. An error prints none,
    # and reading that as "no such check" would hide what did not run.
    text = gh(repo, "pr", "checks", str(pr), *only, "--json", "name,bucket", ok=(0, 1, 8))
    rows = read_json(text) if text.strip() else []
    if not isinstance(rows, list) or not rows:
        raise ArcError(f"gh pr checks {' '.join([str(pr), *only])} gave no check at all")
    return rows


def read_required(repo: Repo) -> list[str]:
    """The checks main requires, by name: one that never reported is in no other list."""
    rules = read_json(gh(repo, "api", "repos/{owner}/{repo}/rules/branches/main?per_page=100"))
    try:
        names = [
            check["context"]
            for rule in rules if rule["type"] == "required_status_checks"
            for check in rule["parameters"]["required_status_checks"]
        ]  # fmt: skip
    except (KeyError, TypeError) as error:
        raise ArcError("the ruleset of main could not be read") from error
    if not names:
        raise ArcError("the ruleset of main names no required check")
    return names


def read_pr(repo: Repo, pr: int) -> dict[str, Any]:
    raw = gh(repo, "api", "graphql", "-f", f"query={PR_QUERY}", "-F", "owner={owner}",
             "-F", "repo={repo}", "-F", f"pr={pr}")  # fmt: skip
    try:
        found = read_json(raw)["data"]["repository"]
        return {**found["pullRequest"], "queue": found["mergeQueue"]}
    except (KeyError, TypeError) as error:
        raise ArcError(f"GitHub gave no answer about pull request #{pr}") from error


def judge(facts: dict[str, Any], tree: str, base: str) -> tuple[str, str]:
    """Is what entered, or what the queue would enter, the candidate? An absence is not a yes."""
    entry = facts.get("mergeQueueEntry")
    landed = facts.get("state") == "MERGED"
    commit = facts.get("mergeCommit") if landed else (entry or {}).get("headCommit")
    if not landed and not entry:
        return "NOT QUEUED", f"the pull request is {str(facts.get('state')).lower()}"
    if not commit:
        if landed:
            raise ArcError("it is merged, and GitHub did not give the merge commit")
        return "NOT BUILT YET", "it is queued and the queue has no commit for it"
    try:
        real, parent = commit["tree"]["oid"], commit["parents"]["nodes"][0]["oid"]
    except (KeyError, IndexError, TypeError) as error:
        raise ArcError(f"GitHub gave no tree or parent for {commit.get('oid')}") from error
    wrong = [] if real.startswith(tree) else [f"its tree is {real[:12]}, not {tree[:12]}"]
    if not parent.startswith(base):
        wrong.append(f"it sits on {parent[:12]}, not {base[:12]}")
    answer = ("LANDED " if landed else "") + ("DIFFERENT" if wrong else "SAME")
    return answer, f"commit {commit['oid'][:12]}: " + ("; ".join(wrong) or "same tree, same base")


def compare(repo: Repo, args: argparse.Namespace) -> int:
    for value in (args.tree, args.base):
        if not re.fullmatch(r"[0-9a-f]{12,40}", value):
            raise ArcError(f"`{value}` is not a hash of 12 to 40 characters")
    answer, why = judge(read_pr(repo, args.pr), args.tree, args.base)
    say(f"{answer}: #{args.pr}, {why}.")
    return 0 if answer.endswith("SAME") else 1 if answer.endswith("DIFFERENT") else 4


# The guard


def record_refusals(repo: Repo, arc: Arc, sealed: Sealed) -> tuple[list[str], list[str]]:
    """Every reason in the record not to land, and what a carried decision has to say."""
    why, carried = [], []
    main = repo.fetch_main()
    if main != sealed.base:
        why.append(f"{repo.moved(sealed.base, main)}, so this is an earlier candidate")
    if arc.fields["Hold"].startswith(("paused", "closed")):
        why.append(f"the arc is held: {arc.fields['Hold']}")
    for name, part in sealed.parts.items():
        row = arc.rows.get(name)
        if not row or row.state != "open":
            why.append(f"{name} is not an open intent in the record")
            continue
        if repo.tip(row) != part.tip:
            why.append(f"{name} changed since this candidate was sealed")
        why += check_refusals(row, sealed)
        problem, lines = decision_refusal(repo, arc, row, sealed)
        why += problem
        carried += lines
        if row.path == "not chosen" or "no landing" in row.path:
            why.append(f"{name} has no path to land by; the record says: {row.path}")
        waiting = [n for n in row.needs
                   if n not in sealed.parts and not arc.rows[n].landed]  # fmt: skip
        if waiting:
            why.append(f"{name} needs {', '.join(waiting)}, which is neither landed nor in it")
    return why, carried


def check_refusals(row: Row, sealed: Sealed) -> list[str]:
    check = row.checked
    if not check or not sealed.named(check.tree, check.base) or re.match(
        "not run", check.found, re.IGNORECASE
    ):  # fmt: skip
        return [f"{row.name} has no check on candidate {sealed.name}; the record says: {row.check}"]
    if BAD_CHECK.search(check.found):
        return [f"{row.name}'s check says NO-GO or FAILED: {row.check}"]
    return []


def decision_refusal(repo: Repo, arc: Arc, row: Row, sealed: Sealed) -> tuple[list[str], list[str]]:
    decided = row.decided
    lacks = f"{row.name} has no person's decision on candidate {sealed.name}"
    if not decided:
        return [f"{lacks}; the record says: {row.decision}"], []
    if decided.answer != "land":
        return [f"{row.name}: the owner said no; the record says: {row.decision}"], []
    if sealed.named(decided.tree, decided.base):
        return [], []
    # What the cell says it was carried to is only text; this works it out again.
    found = carry(repo, arc, decided, sealed)
    if found.why_not:
        earlier = candidate_name(decided.tree, decided.base)
        return [f"{lacks}, and the one on {earlier} does not carry over: {found.why_not}"], []
    return [], [f"{row.name}: {found.lines[0]}", *found.lines[1:]]


def github_refusals(repo: Repo, pr: int, facts: dict[str, Any]) -> list[str]:
    why = []
    if facts["state"] != "OPEN" or facts["isDraft"] or facts["baseRefName"] != "main":
        why.append("it is not an open, ready pull request on main")
    # `gh pr merge` arms auto-merge on a pull request that is not ready, and that joins the queue
    # later, on whatever main is then. So nothing GitHub would wait for may be left.
    if facts["autoMergeRequest"]:
        why.append("auto-merge is on, so it can join the queue by itself; turn it off first")
    if facts["mergeStateStatus"] not in READY:
        why.append(f"GitHub does not say it can merge: {facts['mergeStateStatus'] or 'no state'}")
    threads = facts["reviewThreads"]
    if threads["totalCount"] > len(threads["nodes"]) or not all(
        t["isResolved"] for t in threads["nodes"]
    ):
        why.append("a review thread is not resolved")
    queue = (facts["queue"] or {}).get("entries")
    if queue is None:
        why.append("the merge queue could not be read")
    elif queue["totalCount"]:
        ahead = ", ".join(f"#{n['pullRequest']['number']}" for n in queue["nodes"])
        why.append(f"the queue is not empty: {ahead}")
    reported = read_checks(repo, pr, "--required")
    absent = [n for n in read_required(repo) if n not in {c["name"] for c in reported}]
    if absent:
        why.append(f"required checks have not reported: {', '.join(absent)}")
    unmet = [f"{c['name']} ({c['bucket']})" for c in reported if c["bucket"] != "pass"]
    if unmet:
        why.append(f"required checks are not green: {', '.join(unmet)}")
    return why


def land(repo: Repo, args: argparse.Namespace) -> int:
    try:
        arc = read_arc(repo, args.arc)
        facts, sealed = guard(repo, arc, args.pr)
    except ArcError as error:
        raise ArcError(f"NOT LANDED: #{args.pr}. {error}", error.code) from error
    if not sealed:
        return 1
    say(f"Queueing #{args.pr}: candidate {sealed.name}.")
    return queue_and_follow(repo, args, str(facts["headRefOid"]), sealed)


def guard(repo: Repo, arc: Arc, pr: int) -> tuple[dict[str, Any], Sealed | None]:
    """The sealed candidate this pull request may land, or nothing once every reason is said."""
    facts = read_pr(repo, pr)
    head = str(facts["headRefOid"])
    if not repo.sha(head):
        repo.run("fetch", "-q", "--no-tags", "origin", str(facts["headRefName"]))
    sealed = seal_at(repo, arc.name, head)
    if sealed:
        why, carried = record_refusals(repo, arc, sealed)
        why += github_refusals(repo, pr, facts)
    else:
        why = [f"the pull request's head {head[:12]} is not a sealed candidate of {arc.name}"]
        carried = []
    if why or not sealed:
        say(f"NOT LANDED: #{pr}.")
        for reason in why:
            say(f"  {reason}.")
        return facts, None
    for name in sealed.parts:
        row = arc.rows[name]
        say(f"{name}: path {row.path}")
        say(f"  check: {row.check}")
        say(f"  decision: {row.decision}")
    for line in carried:
        say(f"  {line}")
    say("This does not read verdicts. Whether each one the path requires was given is yours to "
        "confirm.")  # fmt: skip
    every = read_checks(repo, pr)
    for bucket, words in (("skipping", "skipped"), ("cancel", "cancelled"),
                          ("fail", "failed, not required"), ("pending", "unfinished")):  # fmt: skip
        names = [c["name"] for c in every if c["bucket"] == bucket]
        if names:
            say(f"Checks {words}, so they say nothing about this candidate: {', '.join(names)}.")
    others = read_json(gh(repo, "pr", "list", "--state", "open", "--limit", "200",
                          "--json", "number,autoMergeRequest"))  # fmt: skip
    armed = [f"#{o['number']}" for o in others if o["autoMergeRequest"] and o["number"] != pr]
    if armed:
        say(f"These can join the queue by themselves: {', '.join(armed)}.")
    # Those reads took seconds, and main is the one thing GitHub will not pin for us.
    if repo.fetch_main() != sealed.base:
        say(f"NOT LANDED: #{pr}. main moved while it was being checked.")
        return facts, None
    return facts, sealed


# From the enqueue on, this ends with a verdict or with the lost-watcher message, never in silence


closed: list[TextIO] = []


class Stopped(BaseException):
    """A signal. Not an Exception, so that no handler for a failed read can swallow it."""


def tell(text: str) -> None:
    """Say it wherever it can still be heard: a closed pipe must not end the watch."""
    for stream in (sys.stdout, sys.stderr):
        if any(stream is each for each in closed):
            continue
        encoding = stream.encoding or "utf-8"
        try:
            print(text.encode(encoding, "replace").decode(encoding), file=stream, flush=True)
        except (OSError, ValueError):
            # Point it at nothing, or Python fails again when it flushes the stream at exit. A
            # write to it then works, so remember that nobody reads it.
            closed.append(stream)
            try:
                os.dup2(os.open(os.devnull, os.O_WRONLY), stream.fileno())
            except (OSError, ValueError):
                continue
        else:
            return


def ignore_signals() -> None:
    for each in SIGNALS:
        signal.signal(each, signal.SIG_IGN)


def on_signal(number: int, _frame: object) -> NoReturn:
    ignore_signals()
    raise Stopped(signal.Signals(number).name)


def queue_and_follow(repo: Repo, args: argparse.Namespace, head: str, sealed: Sealed) -> int:
    before: dict[signal.Signals, Any] = {}
    try:
        try:
            for each in SIGNALS:
                before[each] = signal.signal(each, on_signal)
            enqueue(repo, args.pr, head)
            return watch(repo, args, sealed.tree, sealed.base)
        except Stopped as stopped:
            why = f"It was stopped by {stopped}."
        except Exception as error:  # noqa: BLE001 - whatever ends the watch must be said
            ignore_signals()
            why = f"{error or type(error).__name__}."
        # Signals are ignored from here until it is said, so that none can cut it short.
        tell(
            f"THE WATCHER IS LOST. {why}\n#{args.pr} may still be queued and can land with no "
            f"comparison. Run now: arc.py compare {args.pr} --tree {sealed.tree} "
            f"--base {sealed.base}"
        )
        return 5
    finally:
        for each, old in before.items():
            signal.signal(each, old)


def enqueue(repo: Repo, pr: int, head: str) -> None:
    try:
        gh(repo, "pr", "merge", str(pr), "--squash", "--match-head-commit", head)
    except ArcError as error:
        tell(
            f"The enqueue call failed, and GitHub may have taken it all the same: {error}. "
            "So this keeps watching."
        )


def fate(repo: Repo, base: str) -> str:
    """What is left of the decision: only a new tree or a moved main spends it."""
    try:
        main = repo.fetch_main()
    except ArcError as error:
        return f"Whether main moved is not known: {error}."
    if main != base:
        return (
            f"{repo.moved(base, main)}, so the decision on this candidate is spent. Build and "
            "seal a new one; the seal says whether the decision carries over."
        )
    return "Neither the tree nor main changed, so the decision still stands."


def watch(repo: Repo, args: argparse.Namespace, tree: str, base: str) -> int:
    """Compare every commit the queue builds, until the pull request has landed or is out."""
    pr, seen = args.pr, ""
    unread = quiet = tries = 0
    was_in = armed = False
    while True:
        try:
            facts = read_pr(repo, pr)
            answer, why = judge(facts, tree, base)
            unread = 0
        except ArcError as error:
            unread += 1
            tell(f"  not read ({unread} of {LOST_AFTER}): {error}")
            if unread >= LOST_AFTER:
                raise ArcError("GitHub could not be read") from error
            pause(args.interval)
            continue
        if f"{answer} {why}" != seen:
            seen = f"{answer} {why}"
            tell(f"{time.strftime('%H:%M:%S')} {answer}: {why}.")
        if answer == "LANDED SAME":
            tell("Record the landing, and build the preview again.")
            return 0
        if answer == "LANDED DIFFERENT":
            tell("WHAT ENTERED IS NOT THE CANDIDATE THAT WAS CHECKED. Tell the owner now.")
            return 1
        if answer == "DIFFERENT" or (tries and answer == "NOT BUILT YET"):
            if tries >= LOST_AFTER:
                raise ArcError(f"#{pr} IS NOT OUT OF THE QUEUE: {why}. Take it out by hand now")
            tries += 1
            attempt(repo, "Taking it out of the queue", "api", "graphql", "-f",
                    f"query={DEQUEUE}", "-f", f"id={facts['id']}")  # fmt: skip
        elif answer == "NOT QUEUED":
            if tries:
                tell(f"Taken out of the queue. {fate(repo, base)}")
                return 1
            if facts["state"] != "OPEN":
                tell("The pull request was closed and did not land.")
                return 1
            if facts["autoMergeRequest"]:
                armed = True
                attempt(repo, "Turning auto-merge off", "pr", "merge", str(pr), "--disable-auto")
            elif armed:
                tell("GitHub armed auto-merge in place of queueing it; that is off again. "
                     f"{fate(repo, base)}")  # fmt: skip
                return 1
            elif was_in and not quiet:
                tell("It left the queue. A failed queue check is a new fact about this candidate: "
                     "read it, and write it in the Check cell before landing this again. "
                     "The bot may put it back once, so this keeps watching. "
                     f"{fate(repo, base)}")  # fmt: skip
            quiet += 1
            if quiet > WAIT_POLLS:
                if was_in or armed:
                    raise ArcError("It left the queue, and the bot may still put it back")
                tell(f"It never joined the queue. {fate(repo, base)}")
                return 1
        else:
            was_in, quiet, tries = True, 0, 0
        pause(args.interval)


def attempt(repo: Repo, what: str, *args: str) -> None:
    """A call the next read will judge, so a failure is said and not raised."""
    try:
        gh(repo, *args)
    except ArcError as error:
        tell(f"{what} failed: {error}")
