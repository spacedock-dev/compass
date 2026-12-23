#!/usr/bin/env python3
"""Check that a project, milestone or issue list is ready for the burndown skill to pick up.

Reads a JSON draft before anything is created, or the live GitHub target. A gap fails the check; a
note does not. `--run-dir` records the result in a burndown run, whose approval asks for it.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, NamedTuple

BURNDOWN_SCRIPTS = Path(__file__).resolve().parents[2] / "burndown" / "scripts"
MAX_ISSUES = 40
# A single issue or a pair has no project around it to check.
CONTAINER_MIN = 3
VERIFY_MIN = 6

OPEN_ENDED = re.compile(r"\b(every|everything|all|any|anything|never|always)\b", re.IGNORECASE)
PRIORITY = re.compile(r"\bPriority:\W*(high|medium|low)\b", re.IGNORECASE)
LIKELIHOOD = re.compile(r"\bLikelihood:\W*\w", re.IGNORECASE)
IMPACT = re.compile(r"\bImpact:\W*\w", re.IGNORECASE)
SIZE = re.compile(r"\bSize:\W*(XS|S|M|L)\b")
DONE_WHEN = re.compile(r"\bDone\b(?: when\b|[: ])", re.IGNORECASE)
A_FILE = re.compile(r"`[^`\n]*(?:/|\.\w{1,5}\b)[^`\n]*`")
DISCOVERIES = re.compile(
    r"\b(late finds?|follow[- ]?ups?|backlog|leftovers?|found (?:along|during|by review))\b",
    re.IGNORECASE,
)
DISCOVERY_HOME = re.compile(r"^#+ .*found along the way", re.IGNORECASE | re.MULTILINE)
VERIFY = re.compile(r"\b(verify|verification|confirm|prove)\b", re.IGNORECASE)


class Finding(NamedTuple):
    gap: bool
    where: str
    text: str


def sections(body: str) -> dict[str, str]:
    """The body's second-level sections by lower-case heading; the text above them is ''."""
    parts = re.split(r"^##\s+(.+?)\s*$", body, flags=re.MULTILINE)
    found = {"": parts[0]}
    for heading, text in zip(parts[1::2], parts[2::2], strict=True):
        found[heading.lower()] = text.strip()
    return found


def bullets(text: str) -> list[str]:
    """Top-level list items, each with its continuation lines."""
    items: list[str] = []
    for line in text.splitlines():
        if re.match(r"(?:[-*]|\d+\.)\s", line):
            items.append(line)
        elif items and line.strip():
            items[-1] += " " + line.strip()
    return items


def check_issue(issue: dict[str, Any], *, contained: bool) -> list[Finding]:
    body = str(issue.get("body") or "")
    parts = sections(body)
    accepted = bullets(parts.get("acceptance", ""))
    unproven = sum("verified by" not in item.lower() for item in accepted)
    found: list[tuple[bool, object, str]] = [
        (True, contained and not issue.get("milestone"), "no milestone"),
        (True, not accepted, "no `## Acceptance` list"),
        (
            True,
            unproven,
            f"{unproven} of {len(accepted)} acceptance lines do not say `Verified by:`",
        ),
    ]
    if "decide" in parts:
        settled = "recommendation" in parts or any(h.startswith("ruled") for h in parts)
        found.append((True, not settled, "a decision with no `## Recommendation`"))
    else:
        found += check_work(issue, body, parts)
    where = f"#{issue['id']} {issue['title'][:60]}"
    return [Finding(gap=gap, where=where, text=text) for gap, applies, text in found if applies]


def check_work(
    issue: dict[str, Any], body: str, parts: dict[str, str]
) -> list[tuple[bool, object, str]]:
    size = SIZE.search(body)
    ranked = LIKELIHOOD.search(body) and IMPACT.search(body)
    promise = " ".join((issue["title"], parts.get("rule", ""), parts.get("expected", "")))
    words = ", ".join(sorted({word.lower() for word in OPEN_ENDED.findall(promise)}))
    building = not is_verification(issue)
    return [
        (True, not PRIORITY.search(body), "no `Priority: high|medium|low`"),
        (False, not ranked, "does not say `Likelihood:` and `Impact:`"),
        (False, not size, "no `Size: XS|S|M|L`"),
        (False, size and size.group(1) == "L", "size L: split it if its parts can land apart"),
        (
            True,
            building and not A_FILE.search(body),
            "names no file or surface, so it cannot be grouped with its neighbours",
        ),
        (
            True,
            building and words and not parts.get("bounds"),
            f"promises {words} with no `## Bounds` saying of what, and when it ends",
        ),
    ]


def is_verification(issue: dict[str, Any]) -> bool:
    return bool(VERIFY.search(str(issue.get("milestone") or "")))


def milestone_gaps(milestones: list[dict[str, Any]]) -> list[Finding]:
    found = []
    for milestone in milestones:
        title = str(milestone["title"])
        where = f"milestone {title}"
        if not DONE_WHEN.search(str(milestone.get("description") or "")):
            found.append(Finding(gap=True, where=where, text="does not say what done means"))
        if DISCOVERIES.search(title):
            text = "holds discoveries, so the project refills itself; use the backlog label"
            found.append(Finding(gap=True, where=where, text=text))
    return found


def cycle(issues: list[dict[str, Any]]) -> list[Any]:
    """Issues left once everything that can be ordered has been; empty when there is no cycle."""
    waiting = {i["id"]: set(i.get("blocked_by", [])) for i in issues}
    while True:
        ready = [n for n, needs in waiting.items() if not needs & waiting.keys()]
        if not ready:
            return sorted(waiting, key=str)
        for number in ready:
            del waiting[number]


def check(plan: dict[str, Any]) -> list[Finding]:
    issues = plan["issues"]
    container = plan.get("kind") != "issues" and len(issues) >= CONTAINER_MIN
    is_project = container and plan.get("kind", "project") == "project"
    found: list[Finding] = []
    readme = str(plan.get("readme") or "")
    if is_project:
        for missing, text in (
            (not DONE_WHEN.search(readme), "does not say `Done when`"),
            (
                not DISCOVERY_HOME.search(readme),
                "no `## Found along the way` section naming the backlog outside this project",
            ),
        ):
            if missing:
                found.append(Finding(gap=True, where="readme", text=text))
    if container:
        found += milestone_gaps(plan.get("milestones", []))
        if len(issues) > MAX_ISSUES:
            text = f"{len(issues)} issues; over {MAX_ISSUES} is usually two projects"
            found.append(Finding(gap=False, where="project", text=text))
    if is_project and len(issues) >= VERIFY_MIN and not any(map(is_verification, issues)):
        text = "no milestone proves the result on real use"
        found.append(Finding(gap=True, where="project", text=text))
    looped = cycle(issues)
    if looped:
        named = ", ".join(f"#{n}" for n in looped)
        found.append(Finding(gap=True, where="project", text=f"blocked in a circle: {named}"))
    for issue in issues:
        if not issue.get("parent"):  # its open sub-issues hold the work
            found += check_issue(issue, contained=is_project)
    return found


ISSUE_FIELDS = """number title body state url milestone{title description}
 subIssues(first:100){totalCount nodes{url}} blockedBy(first:50){nodes{url}}"""


def graphql(query: str, **variables: str | int) -> dict[str, Any]:
    command = ["gh", "api", "graphql", "-f", f"query={query}"]
    for name, value in variables.items():
        command += ["-F" if isinstance(value, int) else "-f", f"{name}={value}"]
    done = subprocess.run(command, capture_output=True, text=True, check=False, timeout=60)
    if done.returncode:
        raise SystemExit(f"check_project: GitHub read failed: {done.stderr.strip()[:300]}")
    data: dict[str, Any] = json.loads(done.stdout)["data"]
    return data


def named(url: str) -> str:
    """`owner/repo#12`, the form the burndown takes for an issue in another repository."""
    owner, repo, _, number = url.split("/")[-4:]
    return f"{owner}/{repo}#{number}"


def from_github(kind: str, raw: list[dict[str, Any]], head: dict[str, Any]) -> dict[str, Any]:
    """The draft shape from live issues, open ones only, numbered as a reader sees them."""
    kept = [i for i in raw if i and i.get("state") == "OPEN"]
    repos = {i["url"].rsplit("/issues/", 1)[0] for i in kept}
    names = {i["url"]: i["number"] if len(repos) == 1 else named(i["url"]) for i in kept}
    milestones = {i["milestone"]["title"]: i["milestone"] for i in kept if i.get("milestone")}
    return {
        "kind": kind,
        "title": head.get("title", ""),
        "readme": head.get("readme") or "",
        "milestones": list(milestones.values()),
        "issues": [
            {
                "id": names[i["url"]],
                "title": i["title"],
                "body": i.get("body") or "",
                "milestone": (i.get("milestone") or {}).get("title"),
                "parent": any(c["url"] in names for c in i["subIssues"]["nodes"]),
                "blocked_by": [
                    names[b["url"]] for b in i["blockedBy"]["nodes"] if b["url"] in names
                ],
            }
            for i in kept
        ],
    }


def load_project(target: str) -> dict[str, Any]:
    owner, number = split_target(target, r"(?:.*/(?:orgs|users)/)?([\w.-]+)(?:/projects)?/(\d+).*")
    query = f"""query($owner:String!,$n:Int!,$after:String){{repositoryOwner(login:$owner){{
      ... on ProjectV2Owner{{projectV2(number:$n){{title readme items(first:50,after:$after){{
      pageInfo{{hasNextPage endCursor}}
      nodes{{content{{... on Issue{{{ISSUE_FIELDS}}}}}}}}}}}}}}}}}"""
    raw: list[dict[str, Any]] = []
    after: dict[str, str | int] = {}
    while True:
        data = graphql(query, owner=owner, n=int(number), **after)
        project = (data.get("repositoryOwner") or {}).get("projectV2")
        if not project:
            raise SystemExit(f"check_project: no project {number} under {owner} is readable")
        raw += [node["content"] for node in project["items"]["nodes"]]
        page = project["items"]["pageInfo"]
        if not page["hasNextPage"]:
            return from_github("project", raw, project)
        after = {"after": page["endCursor"]}


def load_milestone(target: str) -> dict[str, Any]:
    owner, repo, number = split_target(
        target, r"(?:.*github\.com/)?([\w.-]+)/([\w.-]+)/(?:milestones?/)?(\d+).*"
    )
    query = f"""query($owner:String!,$repo:String!,$n:Int!,$after:String){{
      repository(owner:$owner,name:$repo){{milestone(number:$n){{title description
      issues(first:50,after:$after){{pageInfo{{hasNextPage endCursor}}
      nodes{{{ISSUE_FIELDS}}}}}}}}}}}"""
    raw: list[dict[str, Any]] = []
    after: dict[str, str | int] = {}
    while True:
        data = graphql(query, owner=owner, repo=repo, n=int(number), **after)
        milestone = data["repository"]["milestone"]
        if not milestone:
            raise SystemExit(f"check_project: no milestone {number} in {owner}/{repo}")
        raw += milestone["issues"]["nodes"]
        page = milestone["issues"]["pageInfo"]
        if not page["hasNextPage"]:
            return from_github("milestone", raw, milestone)
        after = {"after": page["endCursor"]}


def load_issues(targets: list[str]) -> dict[str, Any]:
    """The issues named and, under each, its whole tree of sub-issues."""
    raw = []
    query = f"""query($owner:String!,$repo:String!,$n:Int!){{
      repository(owner:$owner,name:$repo){{issue(number:$n){{{ISSUE_FIELDS}}}}}}}"""
    queue, seen = list(targets), set()
    while queue:
        pattern = r"(?:.*github\.com/)?([\w.-]+)/([\w.-]+)(?:#|/issues/)(\d+).*"
        owner, repo, number = split_target(queue.pop(0), pattern)
        if (owner, repo, number) in seen:
            continue
        seen.add((owner, repo, number))
        issue = graphql(query, owner=owner, repo=repo, n=int(number))["repository"]["issue"]
        children = issue["subIssues"]
        if children["totalCount"] > len(children["nodes"]):
            raise SystemExit(f"check_project: #{number} has more sub-issues than one read returns")
        queue += [child["url"] for child in children["nodes"]]
        raw.append(issue)
    return from_github("issues", raw, {})


def split_target(target: str, pattern: str) -> tuple[str, ...]:
    match = re.fullmatch(pattern, target)
    if not match:
        raise SystemExit(f"check_project: cannot read the target {target}")
    return match.groups()


def record(run_dir: str, target: str, plan: dict[str, Any], gaps: int) -> None:
    sys.path.insert(0, str(BURNDOWN_SCRIPTS))
    import bdlib  # noqa: PLC0415 - only a burndown run needs it

    with bdlib.update_state(bdlib.run_path(run_dir)) as state:
        issues = [issue["id"] for issue in plan["issues"]]
        state["readiness"] = {"target": target, "errors": gaps, "issues": issues}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--draft", help="a JSON draft, before anything is created")
    source.add_argument("--project", help="OWNER/N or a GitHub project URL")
    source.add_argument("--milestone", help="OWNER/REPO/N or a GitHub milestone URL")
    source.add_argument("--issues", nargs="+", help="OWNER/REPO#N or issue URLs")
    parser.add_argument("--run-dir", help="a burndown run to record the result in")
    args = parser.parse_args(argv)
    if args.draft and args.run_dir:
        parser.error("--run-dir records what is on GitHub, not a draft")
    if args.draft:
        plan = json.loads(Path(args.draft).read_text(encoding="utf-8"))
    elif args.project:
        plan = load_project(args.project)
    elif args.milestone:
        plan = load_milestone(args.milestone)
    else:
        plan = load_issues(args.issues)
    if not plan["issues"]:
        print("check_project: no open issues to check", file=sys.stderr)
        return 2
    found = check(plan)
    gaps = sum(f.gap for f in found)
    for finding in sorted(found, key=lambda f: not f.gap):
        print(f"{'GAP ' if finding.gap else 'note'} {finding.where}: {finding.text}")
    print(f"{len(plan['issues'])} open issues, {gaps} gaps, {len(found) - gaps} notes")
    if args.run_dir:
        target = args.draft or args.project or args.milestone or " ".join(args.issues)
        record(args.run_dir, target, plan, gaps)
    return 1 if gaps else 0


if __name__ == "__main__":
    sys.exit(main())
