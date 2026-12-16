<a name="set-up-the-plan-board"></a>

# Set up Work map

Work map shows your goals, the steps toward each one, the items in each step, and the questions
waiting on you. It reads plan files kept in Markdown, GitHub through `gh`, or Linear through
`linear`. You write one settings file, `compass-plan.json`, in your Compass home, and most people
let their coding agent write it. Nothing in your repositories changes.

Each item on Work map is a lane in your settings, so setting names such as `lane_folders` use that
word.

An older Compass refuses settings this page names. Check yours with the launcher's `--version`
option and read the guide at that release's tag instead, for example
[v3.5.0](https://github.com/spacedock-dev/compass/blob/v3.5.0/docs/how-to/05-plan-board.md).

| Your plan is in | Start here |
|---|---|
| Anything, with a coding agent | [Let your agent set it up](#let-your-agent-set-it-up) |
| GitHub | [Set up a GitHub plan](#set-up-a-github-plan) |
| Linear | [Read a Linear project](#read-a-linear-project) |
| Markdown files | [Set it up yourself](#set-it-up-yourself) |

Every setting is in the [Work map settings reference](18-work-map-settings.md). Agents: read it
when you set up plan files or when `--diagnose` refuses something.

## Let your agent set it up

You need Claude Code, Codex or another agent that can read a web page and run commands. For
GitHub or Linear, you also need `gh` or `linear` installed and signed in. Your agent can help.

1. On the computer running Compass, open Work map and choose Copy under Set up the Work map, or copy
   the prompt below. Only a browser on that computer can open Work map.
2. Paste it into a new session with your agent, and answer its questions.

It will ask you:

- which sources to read;
- to approve `compass-plan.json` before it is saved;
- whether Work map looks right;
- for plan files, whether to turn on the Work map summary, which sends text to your model provider.

```text
Please set up Work map in Compass for me.

1. Find the Compass launcher I use and run it with --version. Read the guide for that version at
   https://raw.githubusercontent.com/spacedock-dev/compass/v<version>/docs/how-to/17-work-map.md
   and use main in place of v<version> only if that address fails. Follow its steps for plan
   files (under Set it up yourself), GitHub or Linear. Use only the settings that guide lists.
2. Ask which sources I use. For GitHub, ask which milestone, parent issue or project to read.
   For Linear, ask for its workspace, project and any project milestone. Tell me how each lays
   out: a milestone lists its items under the goal, while a project's milestones or a parent
   issue's sub-issues with children become steps. For files, ask where they live and read them
   to learn their formats. Ask about anything you cannot tell from the sources I gave you.
3. For a GitHub project or a Linear source, map my status names in words. Map the status for
   work that is built but not shown yet to done.
4. Tell me each item shows its issue's first paragraph and Done when checklist. Set
   "issue_text": false on any source where I don't want that.
5. Show me the compass-plan.json you plan to write before saving it. It is the only file you may
   create or change. Don't edit, move or commit my plan files or anything in my repositories.
6. Run --diagnose and fix anything Plan settings refuses.
   Open Work map and check Sources to see whether each read finished, or ask me what it says.
   Then run --diagnose again and map any status it lists as not in your words map.
7. Ask me to open Work map on the dashboard and tell you whether it looks right.
8. If I use plan files, explain the Work map summary, including what it sends. Turn it
   on only if I say yes.

When you're done, tell me what you set up and anything Compass refused.
```

When your agent is done, open Work map. You can stop reading here. The rest of this page is for
setting it up by hand, and your agent reads it too.

## Set up a GitHub plan

1. Install the GitHub CLI and run `gh auth status --hostname github.com`. If you are not signed
   in, run `gh auth login --hostname github.com`.
2. Copy an example below into `compass-plan.json` in your Compass home, which is `~/.compass`
   unless you set `COMPASS_HOME`. Replace the example names and numbers.
3. Open Work map from the page links, or from Menu on a narrow screen. Sources, at the bottom,
   says whether each read finished.
4. Run the launcher with `--diagnose`. Fix anything Plan settings refuses, and map any status it
   lists as not in your words map.

The standalone program is `spacedock-compass`. For a plugin install,
[find the launcher](26-troubleshooting.md#several-installed-copies).

| Source | Number | Layout |
|---|---|---|
| Milestone | The number in its URL | Its issues sit under the goal, which shows the due date when set. |
| Parent issue | Its issue number | A direct sub-issue with children becomes a step holding them. If Compass cannot verify the child lists, the direct sub-issues sit under the goal. |
| Project | Its project number | Milestones with project issues become steps, dated ones first by due date, then undated ones by milestone number. Only issues become items. |

When a goal has steps, an item in no step goes in Across all steps.

A milestone, with tracker asks and a Done when sentence for the goal:

```json
{
  "version": 1,
  "trackers": [{
    "provider": "github", "kind": "milestone", "repo": "owner/repo", "number": 7,
    "ask_labels": ["needs-me", "needs-review"],
    "review_labels": ["needs-review"],
    "blocked_labels": ["blocked"],
    "issue_text": true,
    "done_when": "Readers can collect reserved books during weekend hours."
  }]
}
```

A parent issue:

```json
{
  "version": 1,
  "trackers": [{"provider": "github", "kind": "parent-issue", "repo": "owner/repo", "number": 42}]
}
```

A project needs two more settings. Run
`gh project field-list <n> --owner <owner> --format json` and copy the Status field's `id` into
`status_field`. In `words`, map each status to a Work map state, including work built but not shown
yet as `done`. Case does not matter.

```json
{
  "version": 1,
  "trackers": [{
    "provider": "github",
    "kind": "project",
    "owner": "owner",
    "number": 3,
    "status_field": "PVTSSF_example",
    "words": {
      "Todo": "not_started",
      "In Progress": "running",
      "Built, not shown": "done",
      "Done": "done"
    }
  }]
}
```

- List up to 32 sources in `trackers`, alone or beside file settings. An issue can serve several
  goals.
- Compass uses your stored `gh` login, which for a project needs access to it and the scope in
  `gh project --help`. See [what the tracker read sends](../../SECURITY.md#plan-reads-from-github).
- Each item shows its issue's first paragraph and Done when checklist. Add `"issue_text": false`
  to a source to skip them.
- A complete read with no issues shows No items found. A failed read adds no goals or item
  progress.
- A source with more than 200 items: Compass reads the first 200, and Work map says its counts
  cover only those. A GitHub project counts drafts and pull requests toward the 200 but shows only
  issues. Pick a milestone or a smaller project to see everything. See
  [what Sources can say](18-work-map-settings.md#what-sources-can-say).

<a name="read-a-workspace-project"></a>

## Read a Linear project

1. Install the `linear` CLI and sign in to the workspace you want Compass to read.
2. Copy the example into `compass-plan.json` in your Compass home, and replace the workspace slug,
   project name and status names.
3. Check Work map and run `--diagnose`, as for GitHub.

```json
{
  "version": 1,
  "trackers": [{
    "provider": "linear", "kind": "project", "workspace": "example", "project": "Example project",
    "words": {"Built, not shown": "done"},
    "done_when": "The new catalog is available to every branch."
  }]
}
```

- For one milestone, set `"kind": "milestone"` and add `"milestone"` with its name or ID. Its
  issues sit under the goal, with status and dates from Linear.
- For the whole project, milestones with issues become steps in Linear's manual order, and issues
  without a milestone go in Across all steps.
- A status left out of `words` falls back to its Linear type: Started shows as In progress and
  Completed as Done. Map any status whose type is wrong, such as work built but not shown yet.
- If Sources says "Set a default team in your tracker CLI.", set one in the `linear` CLI.
- See [how Linear reads work](../../SECURITY.md#plan-reads-from-linear).

<a name="limit-linear-branch-keys"></a>

### Limit branch keys to your repositories

A session joins a Linear item when its branch names the issue's key, such as `eng-12-fix`. The
key counts in any repository, even another organization's, because Compass does not know which are
yours. To limit it, list yours in `branch_repos`:

```json
{
  "version": 1,
  "trackers": [{
    "provider": "linear", "kind": "project", "workspace": "example", "project": "Example project",
    "branch_repos": ["example-org/web", "example-org/api"]
  }]
}
```

Compass reads only a checkout's `origin`, so list your fork too. See
[Linear branch keys across repositories](18-work-map-settings.md#linear-branch-keys-across-repositories).

## Show tracker asks

Add `"ask_labels": ["needs-me"]` to a GitHub or Linear source. Use the exact spelling and case of
each label. Leave `ask_labels` out to keep asks off for that source.

| When | What happens |
|---|---|
| An issue is open, has a listed label and is assigned to your signed-in account for that source | It appears in Waiting on you, once, even if several sources include it. |
| You add `"review_labels": ["needs-review"]` | Asks with that label are reviews, the rest decisions. Each review label must also be in that source's `ask_labels`, or Compass refuses the settings. |
| You write a label list | Use 1 to 32 distinct, nonblank labels of up to 128 characters. |
| A read is incomplete, or Compass cannot confirm every source with `ask_labels` sees one signed-in account (it cannot match accounts across providers) | Waiting on you says "Tracker asks are not measured." Log asks and sessions waiting for a reply still show. |
| An item is Blocked | Its open ask still shows. |
| You select an ask's title | It opens the issue when Compass has a validated address, and the tracker's home page otherwise, such as when a privacy marker matches the repository. |

## Set it up yourself

For plans kept in Markdown files in a Git repository. Matching your file formats is the hard part,
and a coding agent does it best, so consider [letting your agent set it up](#let-your-agent-set-it-up).

| Setting | Points at |
|---|---|
| `goals` in a repository's `files` | Goals, each with an ID such as `G1` |
| `tracker` in `files` | Tracker tables, one row per item with its status |
| `briefs.folder` | Item briefs, one file per item naming the goal it serves |
| `log.path` | An event log of asks and events |
| `decisions`, `inventory`, `diagrams` in `files` | Sections below Goals |

1. Save the [file-only example settings](../../compass/skills/compass/tests/fixtures/plan/stand-in.json)
   as `compass-plan.json` in your Compass home. The installed plugin has the same file at
   `skills/compass/tests/fixtures/plan/stand-in.json`.
2. Under `repos`, give each repository's path, the local branch to read in `ref`, and the committed
   files to read. Replace every `/example/...` path, including `briefs.folder` and `log.path`.
3. Edit the templates until they match the lines in your files. The example file is the full
   template reference.
4. List folders Compass must skip under `private`. Compass cannot detect health information or
   confidential text, so list only files you are happy to see on the page.
5. Open Work map, then run the launcher with `--diagnose` and fix what Plan settings refuses.

If the settings are refused, Work map says so, says where it reads `compass-plan.json` from, and
links here. `--diagnose` gives the reason. Work map updates once the file is fixed. The reference
covers [where the file lives](18-work-map-settings.md#where-the-file-lives),
[files to read](18-work-map-settings.md#files-to-read),
[item state from a tracker table](18-work-map-settings.md#item-state-from-a-tracker-table) and
[private folders](18-work-map-settings.md#private-folders).

### Add steps to a file-based goal

Put step headings under their goal, in order. With the example's list-style goals, use a
level-three heading for each step:

```markdown
## Goals
- G1: Open the paper planetarium
### Step: Sky chart | Done when: Every orbit is labeled.
### Step: Star cards | Done when: Every card names a star.
```

Add this `step` entry under `goals` in `compass-plan.json`:

```json
{
  "step": {
    "heading_level": 3,
    "template": [
      "Step: ",
      {"name": "name", "kind": "text", "max_chars": 200},
      " | Done when: ",
      {"name": "done_when", "kind": "text", "max_chars": 300}
    ]
  }
}
```

Add this `step` entry under `briefs.labels`:

```json
{
  "step": {
    "label": "Step",
    "max_chars": 200,
    "required": false,
    "continuation": "line",
    "form": "label"
  }
}
```

- In an item brief, keep `Serves: G1` and add `Step: Sky chart` on its own line, with the exact
  step name. Every goal the item serves must list that step.
- Leave out `Step` when the item serves the whole goal. It goes in Across all steps if the goal
  has steps.
- Use a step heading level deeper than the goals section and goal headings, and different from the
  goal's Done when level. Every heading at that level in the goals section is a step, up to 1,000
  per file.
- If Sources refuses the goals file, check the heading format and look for a step name used twice
  in one goal. If it refuses a brief, check its step name against each goal in `Serves`.

## Check it worked

1. Run the launcher with `--diagnose` and read **Plan settings**. Each source reads `read`, as in `1. goals: read`, and none says
   `refused`. A draft source with no draft branch reads `branch missing`, which is not a fault.
2. Open Work map. Your goals are listed, each with its steps and items, and Sources shows whether each read finished.
3. With the [Work map summary](#optional-work-map-summary) on, run `--plan-slice` from an item's folder. It prints that item's
   `Goal:`, `Progress:` and `Lane state:` lines. A line that reads `not measured` is explained under that section.

If Plan settings refuses something, see [Fix a refused setting](#fix-a-refused-setting). A goal with no items means no brief names it
in `Serves`. Steps were run for plan files only; reading GitHub or Linear was not run for this guide.

<a name="linking-sessions-to-lanes"></a>

## See which sessions work on each item

For GitHub and Linear items, the easy way is to name the issue in your branch. A live session on a
branch naming exactly one item's issue appears under that item.

| Branch | Names |
|---|---|
| `feature/orc-3-map-plots` | Linear ORC-3: a key counts as a separate word, in any case |
| `1180-links`, `me/1180-links`, `issue-1180`, `#1180` | GitHub #1180, in a checkout whose `origin` is that issue's repository on GitHub |
| `1180.fix-typo`, `orc-3.wip` | Their issues: a `.` followed by a word other than `x` is no version |
| `orc-3x`, `fix-1180`, `2026-12-01-notes`, `release/1.2` | Nothing |
| `release/2.x`, `py-3.12`, `#2.x` | Nothing: a number or key followed by `.` is a version |
| A branch naming two items' issues, or none | No item |

A GitHub number counts when it starts a part of the branch, follows `issue`, `issues` or `gh`, or
is written `#1180`.

A session on a branch that names no issue, such as `main`, can name its item in what you type
instead. Paste the issue's link, such as `https://github.com/owner/repo/issues/1180` or a Linear
issue link, or write `owner/repo#1180`, in the session's first prompt or your latest one. A session
whose prompt names exactly one item's issue appears under that item, even after it ends. A bare
`#1180` or `ORC-3` does not count, because it could be something else. Compass keeps the first
140 characters of a prompt, so put the link near the start.

A running Claude Code session also appears under an item when it, or a subagent it started, edits
files in a checkout whose branch names the item's issue. A session on `main` that has subagents
work in `1180-links` appears under #1180 while they work. Edits only add a session to an item.
Compass reads only a session's recent edits, so they never let another item say no session is on
it.

The other way works for every item: map a folder to it with `lane_folders`. Sessions in that
folder then appear under the item.

```json
"lane_folders": {"hull": "/Users/me/work/hull"}
```

- For plan files, use `briefs.lane_folders`, keyed by the item's brief slug.
- For GitHub and Linear, put `lane_folders` at the top level, keyed by the item's stable `id`. Ask
  your agent to read it from the local response (`GET /api/plan`). It survives title changes.
- Each map takes up to 200 entries.
- A folder wins. A session inside exactly one item folder joins that item, whatever its branch. A
  session inside two joins neither, and its branch is not used.
- An ended session joins only by folder or by a prompt, since its checkout may be on another
  branch now.
- A session on a branch that names no issue, such as `main`, is not evidence that nobody works on
  an item. An item that no other session settles says Compass can't tell.
- Live sessions sharing a checkout all follow its current branch.

When Compass cannot be sure, an item says "Compass can't tell which sessions work on this". See
[what an item says about its sessions](18-work-map-settings.md#what-an-item-says-about-its-sessions)
and [branch matching limits](18-work-map-settings.md#branch-matching-limits).

<a name="optional-give-each-new-session-its-lane-summary"></a><a id="optional-session-summary"></a>

## Optional Work map summary

With it on, a Claude Code or Codex session started in a file-based item's folder begins
with that item's goal, state and progress in its context. Compass calls no model for it. It covers plan files only.

That text goes to the session's model provider and is saved in the harness's session files. Read
[what the hook sends](../../SECURITY.md#what-can-reach-into-a-session) before turning it on.

1. Install the Compass plugin in each Claude Code or Codex account that should get the summary.
   `python3` on the harness's PATH must be
   [3.12 or newer](02-old-python.md).
2. In Codex, [approve the hooks](06-codex-hooks.md).
3. Add `"summary": {"enabled": true}` at the top level of `compass-plan.json`.
4. Start each session inside its item's folder from `briefs.lane_folders`, or set `COMPASS_LANE` to
   the item's brief slug in the session's environment.
5. Preview what a session would get with
   [`--plan-slice`](../../HOW_TO_USE_TERMINAL.md#preview-the-plan-summary), run from the same folder.

The setting is read when each session starts, even with the dashboard down. State and progress
come from what the dashboard saved at its last plan read, and read not measured when that is
missing, over 24 hours old, from other settings, or when a declared tracker table or goals file is
no longer admitted ([saved lane states](../../SECURITY.md#saved-lane-states-for-the-session-summary)).
To turn it off, remove `summary` or set `"enabled": false`.

<a name="turn-the-plan-board-off"></a>

## Pause or turn off Work map

- Start Compass with `--no-plan-trackers` to stop tracker CLI reads for the run. For a plan with
  only a tracker and an event log, use the flag so the local log stays available. Remove the last
  tracker declaration and any top-level `lane_folders` only if the remaining settings are valid as
  a standalone file plan.
- Start Compass with `--no-plan` to hide Work map for the run.
- Removing `compass-plan.json` does not hide Work map. It stays in the page links and shows the
  setup prompt, ready to copy.

[The command manual](../../MANUAL.md#workflow-and-event-controls) has both options.

## Fix a refused setting

When Work map says the settings were refused, run the launcher with `--diagnose`. Its Plan
settings section names the entry and the reason, never a value from your file.

- [When --diagnose refuses something](18-work-map-settings.md#when---diagnose-refuses-something)
  lists each refusal and its fix.
- [What Sources can say](18-work-map-settings.md#what-sources-can-say) covers a source that did
  not read.
- [Published plan fields](../../SECURITY.md#published-plan-fields) lists every field Work map can
  show.
