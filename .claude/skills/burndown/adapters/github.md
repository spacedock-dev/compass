# GitHub adapter

Every tracker write stays in GitHub. Never require Linear, run `linear-deep-dive` or
`sync-project`, or mirror into Linear.

## Prerequisites

Authenticated `gh` (`gh auth status`). Native sub-issues, dependencies and milestones go through
`gh api`. A Projects board needs the `project` scope (`gh auth refresh -s project`); without it,
say so and stop before the board read.

Resolve each issue to owner, repository and number, and keep its URL and API ID: REST relationship
writes take the numeric ID.

Each group has a **code repository**, where its PR goes: the issue's own unless the issue or its
milestone names another. Bind it before building with `run_state.py set <run-dir> groups.<g>.repo
OWNER/REPO` and `groups.<g>.checkout <path>`. Another repository needs a profile, such as
[paseo-plugins](../profile/paseo-plugins.md); its scripts run from its checkout with
`BURNDOWN_PROFILE` naming it. Tracker writes stay in the issue's repository.

Mask anything credential-shaped when quoting. Public receipts carry no internal tracker keys or
links.

## Load

**Issue.** Read it, every page of its comments and its native sub-issues. With children, walk the
tree recursively, closed intermediate parents included, deduplicated by repository and number. The
root is the container, not a task; its unallocated acceptance becomes a proposed child or an owner
question. With no children the scope is that issue.

**Milestone.** All issues, both states, oldest first; filter out PRs:

```bash
gh api --method GET --paginate 'repos/OWNER/REPO/issues?milestone=N&state=all&sort=created&direction=asc&per_page=100' \
  --jq '.[] | select(.pull_request | not) | [.number, .state, .title] | @tsv'
```

A milestone name needs an exact match; ask on several.

**List** (named issues, or a search from an `issues?q=` URL or `--issues`). Refuse a reference to
another tracker repository. For a search, add `repo:OWNER/REPO is:issue` and page to exhaustion:

```bash
gh api --method GET --paginate search/issues -f q='repo:OWNER/REPO is:issue is:open label:security' \
  -f per_page=100 --jq '.items[] | [.number, .state, .title] | @tsv'
```

Over 1,000 results is not a scope: ask to narrow it.

**Board** (a Projects URL). Items in both states, so closed items still get their closure checks:

```bash
gh project item-list N --owner OWNER --limit 1000 --query 'is:issue' --format json \
  --jq '.items[] | [.id, .content.repository, .content.number, .status, .title] | @tsv'
gh project view N --owner OWNER --format json --jq .id
gh project field-list N --owner OWNER --format json
```

Exactly 1,000 items may be truncated: say so and ask to narrow. A view URL's filter is not applied
by `item-list`: print what was read and confirm it, or pass the view's filter as `--query`. Items can
span repositories; refuse one whose code repository has no profile. Store the board in run state once:
`run_state.py set <run-dir> tracker_ids.project '{"number":N,"owner":"OWNER","id":"…","status_field":"…","options":{"In Progress":"…","Done":"…"}}'`
and each item ID under `tracker_ids.project_items.<number>`.

For a list or board, freeze the resolved issues in the plan by number, with the query beside it:
the plan's list plus what this run files into it is the scope. A listed issue with native children
expands as an issue does.

Native membership is authority: a checklist, a mention or a PR link is not.

For each issue: read body, comments, labels, assignees, `state`, `state_reason`, native `status`,
parent, children, `blocked_by`, `blocking`, linked PRs and closure evidence.

- `open` is unfinished. `closed`/`not_planned` is waived, not shipped. A `closed`/`completed` code
  issue counts only with evidence its change reached its code repository's `main`.
  Investigate missing or contradictory reasons.
- GitHub states do not encode ready or blocked: use native blockers, the native Status, the board
  Status and an explicit work claim.
- Find work in flight (linked PRs, timeline, branch heads, `git worktree list`) before opening a PR.
  A merge into a feature branch is not delivery.
- Another author's open PR is theirs: reuse its plan slot or mark it external, never compete with
  it.
- Parent and child is membership, not order. Order comes from native dependencies; a prerequisite
  named only in text becomes a proposed dependency repair. An unavailable dependency read leaves
  order unknown: report it.

## Understand

The plan-stage subagent reads the issue, comments, dependencies, linked PRs and code, and writes
the analysis file. Read the contract notes in the issue, its ancestors' comments and its milestone
description; they are context, not scope.

**Work start.** Set the assignee, the native Status, any board item's Status and one status
comment; keep the IDs in run state.

```bash
gh issue edit N -R OWNER/REPO --add-assignee "@me"
gh api graphql -f query='{repository(owner:"OWNER",name:"REPO"){planningStatuses(first:20){nodes{id name}}}}'
gh api graphql -f query='mutation($i:ID!,$s:ID!){setIssueStatus(input:{issueId:$i,statusId:$s}){clientMutationId}}' -f i=NODE_ID -f s=STATUS_ID
gh api repos/OWNER/REPO/issues/N --jq '.node_id, .status.name'
gh project item-edit --id ITEM --project-id PROJECT --field-id STATUS_FIELD --single-select-option-id IN_PROGRESS
gh api --method POST repos/OWNER/REPO/issues/N/comments -F body=@status.md --jq .id
```

The native Status is not the board's; set it even without a board, IDs in
`tracker_ids.statuses.OWNER/REPO`. `Closes #N` in a PR body moves it to In review and closing to
Done; read it back as each PR opens and set it where it did not move (`Part of`, a stack layer).

Keep the comment ID in `tracker_ids.status_comments.N` and update that one comment with
`gh api --method PATCH repos/OWNER/REPO/issues/comments/<id> -F body=@status.md` at every stage
change (build, review done, fix round, PR open, CI red, landed, stopped); never post a second.

Use existing labels when approved; do not invent states, fields or `journey:*`/`move:*` labels.
User value briefs use public promise wording.

## PR links

A finishing PR says `Closes #N`, one line per issue (`Closes OWNER/REPO#N` across repositories). A
partial layer says `Part of #N`. Never put a parent's closing keyword on a PR that finishes one
child. Closing keywords work only on PRs targeting the default branch: stack layers need explicit
reconciliation once the stack reaches `origin/main`.

## Reconcile

Once the finishing change is on its code repository's `main`, per issue in dependency order:

1. Verify the delivered criteria and the merge. Close as completed if automation did not. Keep a
   partial issue open; correct a premature closure as a repair.
2. Read the native Status back as `Done` (set it if not), set any board Status to `Done`, and
   update the status comment.
3. Correct the parent's or milestone's remaining-work notes: update this run's progress comment on
   a parent, or the milestone description. Never overwrite a reporter's text.
4. Record a contract a remaining issue needs in that issue or the container's notes, linked; remove
   obsolete notes.
5. Re-read dependents and name newly ready work. Keep accurate dependencies as history.
6. Draft any public promise wording change for `sync-docs`.

Post one receipt on the issue covering these, with not-applicable reasons, the PR, merge commit,
checks and remaining work; update it on retries. Check public drafts with
`python3 scripts/validate_plugins.py --public-text FILE` and read the published text back.

## Discoveries

- **Introduced** by this run: a native sub-issue of the root, an issue in the milestone, or, for a
  list or board, a new issue added to the frozen list (and to the board with
  `gh project item-add N --owner OWNER --url <issue url>`). Give it a blocking dependency on a
  non-owner-gated Verification issue when one exists.
- **Pre-existing**: an issue outside the tree, milestone, list and board, with the run's backlog
  label (ask for its name in the plan; `plan-hardening` is the usual one), linked back as related.

## Finish

Refetch membership, states, dependencies and parent acceptance. Close a parent only when its
criteria are met, every in-scope issue has a verified disposition and Verification ran last; post a
short final comment. Close a milestone only when its scope and acceptance are complete, and replace
stale remaining-work text with a completion note. A single-issue run closes that issue and updates
its parent's or milestone's progress, but closes neither. A list or board run closes no container;
the board's own status is the owner's call.
