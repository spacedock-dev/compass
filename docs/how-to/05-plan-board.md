<a name="set-up-the-plan-board"></a>

# Set up Work map

Work map shows your goals, the items that serve them, and the questions waiting on you.
Use plan files, GitHub through `gh`, or Linear through `linear`. A GitHub milestone can show its due date. Linear can supply target, update and completion dates.

You write one settings file, `compass-plan.json`. Most people have their coding agent write it.

## Let your agent set it up

On the Compass computer, open Work map and choose Copy under Set up the Work map. Paste the
prompt into a Claude Code or Codex session. You can also copy it here.

```text
Please set up Work map in Compass for me.

1. Read https://raw.githubusercontent.com/spacedock-dev/compass/main/docs/how-to/05-plan-board.md
   and follow the steps for plan files, GitHub or Linear.
2. Ask which sources I use. For GitHub, ask which milestone, parent issue or project to read.
   For Linear, ask for its workspace, project and any project milestone. Check which
   settings the installed Compass version supports for that tracker. For files, ask where they live
   and read them to learn their formats. Ask about anything you cannot tell from the sources I gave you.
3. Show me the compass-plan.json you plan to write before saving it. It is the only file you may
   create or change. Don't edit, move or commit my plan files or anything in my repositories.
4. Run --diagnose to check the declarations and whether Compass can find the CLI.
   Open Work map and check Sources to see whether the tracker read succeeded.
5. Ask me to open Work map on the dashboard and tell you whether it looks right.
6. Explain the optional session summary, including what it sends. Turn it on only if I say yes.

When you're done, tell me what you set up and anything Compass refused.
```

## Set up a GitHub plan

1. Install the GitHub CLI and run `gh auth status --hostname github.com`.
   Sign in to GitHub.com with `gh auth login --hostname github.com` if needed.
2. Copy an example below into `compass-plan.json` in your Compass home
   (`~/.compass` unless you set `COMPASS_HOME`). Replace the example names and numbers.
3. Run `spacedock-compass --diagnose` and check Plan settings. Diagnosis checks the declaration
   and whether Compass can find the CLI. For a plugin install,
   [find the launcher](../../HOW_TO_USE.md#find-the-copy-your-commands-will-run).
4. On the Compass computer, choose Work map from the page links or from Menu on a narrow screen.
   Check Sources for the read state and wait for the next refresh if Compass is still reading GitHub.

A milestone uses the number in its URL. Its issues appear directly under the goal, which shows
the milestone's due date when set.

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

A parent issue uses its issue number. A direct sub-issue with children becomes a step, and its
children appear under that step. A direct sub-issue without children goes in Across all steps
when the goal has steps. If Compass cannot verify the child lists, it shows the direct sub-issues
under the goal.

```json
{
  "version": 1,
  "trackers": [{"provider": "github", "kind": "parent-issue", "repo": "owner/repo", "number": 42}]
}
```

A Projects v2 source uses its project number. Only issues become lanes. Milestones with project
issues become steps, with dated milestones first in due date order and undated milestones in
milestone number order. Issues without a milestone go in Across all steps when the goal has steps. Run
`gh project field-list <n> --owner <owner> --format json` and copy the `id` for the **Status**
field into `status_field`. Match the option names your project uses in `words`.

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

- You can put up to 32 sources in `trackers` or add it to existing file settings. An issue can
  serve several goals.
- For a project, your stored login needs access to that project and the scope described in
  `gh project --help`.
- Compass uses your stored GitHub CLI login. See
  [what the tracker read sends](../../SECURITY.md#plan-reads-from-github).
- A complete read with no issues shows **No items found**. An incomplete issue read supplies no
  goals or lane progress of its own.

<a name="read-a-workspace-project"></a>

## Read a Linear project

Install the `linear` CLI and sign in to the workspace you want Compass to read. Copy the
example into `compass-plan.json` in your Compass home, then replace the workspace slug and
project name. Run `spacedock-compass --diagnose` and check Sources in Work map.

```json
{
  "version": 1,
  "trackers": [{
    "provider": "linear", "kind": "project", "workspace": "example", "project": "Example project",
    "issue_text": false,
    "done_when": "The new catalogue is available to every branch."
  }]
}
```

To read one milestone within the project, set `"kind": "milestone"` and add `"milestone"`
with its name. Issues appear directly under that milestone's goal, with status and dates from
Linear. When you read the whole project, milestones with issues become steps in Linear's manual
order. Issues without a milestone go in Across all steps when the goal has steps.
[How Linear reads work](../../SECURITY.md#plan-reads-from-linear).

This example turns off issue text. Omit `issue_text` or set it to `true` to show the issue summary
and checklist whenever Compass can read them.

<a name="limit-linear-branch-keys"></a>

### Limit branch keys to your repositories

A session joins a Linear lane when its branch names the issue's key, such as `eng-12-fix`. Compass
does not know which repositories belong to your workspace, so by default the key counts in any
repository. To limit it, add `"branch_repos"` to the source, listing each repository as
`owner/repo`:

```json
{
  "version": 1,
  "trackers": [{
    "provider": "linear", "kind": "project", "workspace": "example", "project": "Example project",
    "branch_repos": ["example-org/web", "example-org/api"]
  }]
}
```

With the list, a key in a branch names its lane only in a checkout whose `origin` is one of those
repositories on github.com. Case does not matter. Compass reads only `origin`, so if you work from
a fork, list the fork too. A checkout with no `origin`, or one on another repository, names nothing
for that source. A checkout whose repository Compass cannot place, such
as one on an SSH host alias, might be one of yours, so the lane says Compass can't tell instead of
saying it found no session. [The limits below](#branch-matching-limits) list when that happens.

Compass refuses the settings file, and the diagnosis says "Tracker N: invalid branch_repos ...", when the
value is not a list of one to 32 `owner/repo` names, or repeats a name in any case. Only Linear
sources take it. Leave it out and matching stays as before.

When two Linear sources read the same issue, such as a project and one of its milestones, Compass
combines their lists. The key names its lane in a repository either source lists. If one of them
has no `branch_repos`, the key counts in any repository. Declare each project once, by name or by
ID: when one project is declared twice, only the newer read's list applies. Compass reads the list
from your settings file and never publishes it.

## Show tracker asks

Add `"ask_labels": ["needs-me"]` to a GitHub or Linear source. An issue appears in
**Waiting on you** when it is open, has one of the listed labels and is assigned to your
signed-in account for that source. Use the exact spelling and case of each label. Omit
`ask_labels` to leave asks off for that source. Each matching issue appears once even if several
sources include it. The title opens the issue when Compass has a validated address for it, and
the tracker's home page otherwise, for example when a privacy marker matches the repository.

Tracker asks are decisions by default. Add `"review_labels": ["needs-review"]` to mark
asks with that label as reviews. Copy each review label into `ask_labels` on the same source.
Compass refuses the settings if a review label is missing from that source's ask list.
Each list takes 1 to 32 distinct, nonblank labels of up to 128 characters each.

Every source with `ask_labels` needs a complete read and must identify the same signed-in account.
Compass cannot establish that account match across providers. When a read is incomplete or
account agreement is unknown, Waiting on you says "Tracker asks are not measured." Log asks
and sessions waiting for a reply remain available.

## Pause tracker reads

- Start Compass with `--no-plan-trackers` to stop tracker CLI reads for the run. For a plan
  with just a tracker and an event log, use the flag so the local log stays available. Remove
  the last tracker declaration and any top-level `lane_folders` only if the remaining settings
  are valid as a standalone file plan.
- Use `--no-plan` to turn off Work map for the run. Removing the settings file does
  not hide Work map. It shows the setup prompt instead.

## Set it up yourself

Use these steps if you keep your plan in files.

1. **Copy the example.** Save the [file-only example settings](../../compass/skills/compass/tests/fixtures/plan/stand-in.json)
   as `compass-plan.json` in your Compass home: `~/.compass`, or the folder in `COMPASS_HOME`.
   The installed plugin has the same file at `skills/compass/tests/fixtures/plan/stand-in.json`.
   See [Where the file lives](#where-the-file-lives).
2. **Point it at your files.** Under `repos`, give each repository's path, its local branch in `ref`,
   and the committed files Compass should read. See [Files to read](#files-to-read).
3. **Describe your formats.** Replace every `/example/...` path, and set your lane-brief folder in
   `briefs.folder` and your log in `log.path`. Then edit the templates until they match the lines in
   your goals, tracker, lane briefs and log. See
   [Lane state](#lane-state-from-the-tracker) and [Linking sessions](#linking-sessions-to-lanes).
4. **Mark anything private.** List folders Compass must skip. See [Private folders](#private-folders).
5. **Check it.** Run the dashboard launcher with `--diagnose` and read the **Plan settings** section.
   Fix what it refuses. See [When --diagnose refuses something](#when---diagnose-refuses-something).
6. On the Compass computer, choose Work map in the page links. On a narrow screen, open Menu first. If Compass refuses the settings, Work map says why, says where it reads
   `compass-plan.json` from, and links here. Work map updates once the file is fixed.

To find the launcher for step 5, see
[Find the copy your commands will run](../../HOW_TO_USE.md#find-the-copy-your-commands-will-run).
With the standalone program it is `spacedock-compass --diagnose`.

### Add steps to a file-based goal

Put the step headings under their goal in the order you want them listed. For example, with the
list-style goals in the example settings, use a level-three heading for each step.

```markdown
## Goals
- G1: Open the paper planetarium
### Step: Sky chart | Done when: Every orbit is labelled.
### Step: Star cards | Done when: Every card names a star.
```

Add this `step` entry under `goals` in `compass-plan.json`.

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

Add this `step` entry under `briefs.labels`.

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

In a lane brief, keep `Serves: G1` and add `Step: Sky chart` on its own line. Use the exact step
name. If a lane serves several goals, each goal must list that step name. Leave out `Step` when
the lane serves the whole goal. It goes in Across all steps if the goal has steps.

Use a step heading level deeper than the goals section and any goal headings, and distinct from
the goal's Done when heading level. Compass treats each heading at that level in the goals
section as a step. Each goals file can list up to 1,000 steps. If Sources refuses the goals file,
check the step heading format and check for duplicate step names within a goal. If it refuses a
lane brief, check the step name against each goal listed in `Serves`.

## Settings reference

### Where the file lives

- Put `compass-plan.json` in your Compass home, outside every Git repository.
- Save it as a regular file you own.
- For a file-only plan, keep every top-level section from the file example. With a `trackers`
  list, local sections are optional. Include the settings section for each file kind you list
  under `repos`.
- Use JSON with `"version": 1`. Compass refuses comments, duplicate keys and unknown keys.

### Tracker settings

| Setting on a `trackers` entry | What it does |
|---|---|
| `done_when` | Shows your sentence under **Done when** on the goal. You can add it to any GitHub or Linear source. Use a nonblank string on one line, up to 128 characters, with no control characters. Omit it if you have no completion condition to list. |
| `ask_labels` | Selects labeled issues for **Waiting on you**. See [Show tracker asks](#show-tracker-asks). |
| `review_labels` | Marks matching asks as reviews. Use labels also listed in `ask_labels` on the same source. |
| `blocked_labels` | Marks an item Blocked when a label matches exactly, including case. Use the same list format as `ask_labels`. |
| `issue_text` | Defaults to `true` for GitHub and Linear. Set `"issue_text": false` to skip reading issue summaries and checklists for this source. Checklist counts are unavailable with the setting off. See [published plan fields](../../SECURITY.md#published-plan-fields). |
| `branch_repos` | Limits where a Linear issue key counts as a branch match. See [Limit branch keys to your repositories](#limit-branch-keys-to-your-repositories). |

If two entries with current reads for the same goal give different sentences, Work map shows the
sentence from the entry listed first.

A blocked item can still have an open tracker ask in Waiting on you. An unfinished dependency
appears under Waits on and leaves the item state alone. Use your own status names in `words` for
a GitHub project or Linear source, including the name you use for work built and waiting to be
shown. Open Work map to let Compass read the trackers, then run `--diagnose` and look under
Plan settings for status words missing from your map. Diagnosis names unmapped words from plan
files too. If it says tracker statuses were not checked, check Sources on the board to see
whether the read finished.

### Files to read

Under `repos`, Compass reads only the files you list, as committed on the local branch you name.
It never reads uncommitted edits or fetches from a Git remote.

| You write | Work map shows it as |
|---|---|
| `"plan/parts.md"` | its kind and position, such as `inventory 2` |
| `{"path": "plan/parts.md"}` | the same |
| `{"path": "plan/parts.md", "label": "Spare parts"}` | `Spare parts` |

A label:

- has at most 40 characters and no slash;
- can't repeat a file's name or path, or a name Work map would give, such as `inventory 2`;
- must differ from every other label in the same repository.

### Lane state from the tracker

Your tracker is a Markdown table. Each lane takes its state from the one row that names it.

- Add a column that holds each lane's brief slug, and name its header in `tracker.lane_column`.
- Put exactly one slug in each lane cell.
- Map each status word you use to one of `not_started`, `running`, `waiting`, `blocked`, `done`
  or `dropped`. Work map shows them as Planned, In progress, Waiting on you, Blocked, Done and Dropped.

A lane reads as **not measured** when:

- no row names it;
- two rows name it;
- a cell such as `hull, paint` or `hull.` mentions it. That cell counts against every lane it
  mentions.

Work map counts the items with a measured state. Dropped items and items without a measured
state stay visible and are left out of progress. When a work source could not be fully read, All
work names that limit. Declared design, tracker, and diagram files appear in their own sections
below Goals.

Once you declare `tracker.lane_column`, every tracker table must have that column exactly once.
A table with none of your declared headers is ignored.

### Linking sessions to lanes

For lanes from a tracker CLI, put `lane_folders` at the top level. Ask your agent to read the lane's
stable `id` from the local response (`GET /api/plan`) and use it as the key. The ID stays
the same when the issue title changes.

For lanes from files, use `briefs.lane_folders` and map each lane's brief slug to its working
folder.

```json
"lane_folders": {"hull": "/Users/me/work/hull"}
```

Sessions started in that folder then appear under the item.

Work map uses the latest published session list, including All sessions when that view refreshed
most recently. Work map keeps the matches it can confirm and says **Compass can't tell which sessions
work on this** if the latest list is missing a session from the other view's last refresh or
Compass had trouble reading a harness's sessions. The same note appears if the default view left
out a session that went quiet before its time window and has no recorded end. This can happen more
often with `--no-events` or with a harness that does not report session ends.
An old Antigravity or Cursor worker is covered when its parent session is visible or has a
confirmed end. Work map keeps the note when Compass cannot confirm which session the worker belongs to
or when that session last wrote.

For a lane from GitHub or Linear you can skip `lane_folders`: name the issue in the branch. A
session working in a checkout whose branch names exactly one item's issue appears under that item.

- A Linear key counts as a separate word in the branch, in any case: `feature/orc-3-map-plots`
  names ORC-3, and `orc-3x` names nothing.
- A GitHub issue number counts when it starts a part of the branch (`1180-links`,
  `me/1180-links`), follows `issue`, `issues` or `gh` (`issue-1180`), or is written `#1180`. It
  counts only when the checkout's `origin` is that issue's repository on GitHub.
- `fix-1180`, dates such as `2026-12-01-notes` and versions such as `release/1.2` name no issue.
  A number or key followed by `.` is a version too, so `release/2.x`, `py-3.12` and `#2.x` name
  nothing. A `.` followed by a word other than `x` does not make a version: `1180.fix-typo` and
  `orc-3.wip` still name their issues.
- A branch that names two lanes' issues, or none, puts the session under no lane.
- A session that has ended joins only by lane folder, because the checkout may be on another
  branch now. Several live sessions in one checkout share its current branch, so each of them
  appears under the lane that branch names.
- A bare repository has its own branch and remote, including when it sits inside another
  checkout. For a linked worktree, Compass checks the layout of its shared Git directory.
  If Compass cannot verify the repository layout, the affected lanes say Compass can't tell.
  This also applies to a session inside a linked worktree's Git metadata folder.

Compass reads only the checkout's `HEAD` (in a reftable checkout, its ref tables), the branch's
own ref, to follow it when it is a symbolic ref, its `origin` setting and any `insteadOf` rewrite
in its own Git config for this, and only for folders your privacy settings allow. The session
explanation can show a matched branch after Compass checks it for private paths, masks links
and credentials, and caps its length. The remote stays in memory. `--no-git` stops these reads. An open tracker lane says
Compass can't tell if it has no usable lane folder or if a running session outside the lane
folders could be on its branch. Compass still lists sessions it matched by folder.

A lane folder comes first. A session inside exactly one lane folder goes to that lane whatever its
branch says. A session inside two lane folders goes to neither, and its branch is not used.

An open lane says what Compass could find out about its sessions:

| The lane says | Because |
|---|---|
| Compass found no session for this | The lane has a usable folder or Compass read a branch that could have named its issue. No session matched and Compass found no unresolved session that could belong to this lane. A branch such as `main` can supply evidence without naming any issue. |
| Compass can't tell which sessions work on this | Compass could not read a session store or could not place a session that might belong to this lane. A running session with no recorded working folder could be on any lane Compass can match. Any known matches still appear. With no matches, the same note can mean the lane lacks usable folder or branch evidence, or its tracker sources disagree about which issue it serves. |
| Sessions not checked yet | The board has yet to publish its sessions or to catch up with a confirmed match. |

An open ask linked to a lane also shows **Compass can't tell which sessions work on this** when
the lane carries that note. A Done or Dropped lane itself shows its known session links and
omits these notes.

<a name="branch-matching-limits"></a>

Branch matching has limits, and these are known:

- A number that starts a part of the branch counts even when it means something else. In a
  checkout of the lane's repository, `2024-cleanup` names issue #2024 and `deps/3-bump` names #3,
  if that issue is one of your lanes. A word such as `py-312` or `node-18` reads as a Linear key,
  and names a lane only if your project has that exact issue.
- Without `branch_repos`, a Linear key counts in any repository, because Compass does not know
  which repositories belong to your workspace. A session on `eng-12-fix` in another organisation's
  repository joins your ENG-12 lane. [List your repositories](#limit-linear-branch-keys) to stop
  that.
- With `branch_repos`, a checkout Compass cannot place makes the lane say Compass can't tell when
  its branch names that lane's key, or when its branch could not be read. Unless the lane has a
  lane folder, a listed source's lane also cannot say Compass found no session until a session in
  one of the listed repositories has been checked.
- Compass reads only the checkout's own Git config and its worktree config. When an `insteadOf`
  rewrite there could change where `origin` points, or Compass cannot parse a rewrite, an include
  or the `origin` setting, Compass does not know the checkout's repository. So does an `origin` on
  a host other than github.com, such as the SSH host alias `git@github-work:owner/repo.git`. A
  branch in such a checkout that names a GitHub issue number makes the GitHub lanes with that
  number say Compass can't tell, and so does every other lane that branch names. If its branch
  could not be read, every GitHub lane says that. A branch that names no issue, such as `main`,
  changes nothing.
- A checkout whose config has a remote Git would refuse to load makes the checkout one whose
  repository Compass does not know. That is any remote, not only `origin`, with an invalid `fetch`
  or `push` refspec, a boolean such as `mirror` that is not one, or a key written without `=`, and an
  `origin` URL that is not valid text. Git would fetch from nowhere in the first case, so naming a
  repository would be a guess. A refspec written in quotes or with a comment also counts, though
  Git reads it. Git itself writes a quoted refspec for a branch or remote whose name has `#`, `;`
  or `"`, such as a `--single-branch` clone of `fix#12`. A boolean written as a number other than
  a plain `0` or `1` also counts. Compass does not
  check your global Git config or settings outside `[remote]`, so a bad value there, such as
  `core.bare = maybe`, still leaves the repository named even though Git refuses it.
- A checkout with an older `remotes/origin` or `branches/origin` file in its Git folder counts as
  one whose repository Compass does not know, even if its config names an origin too. Compass
  looks for the file and does not read it.
- A rewrite in your global or system Git config is not seen, so the checkout counts as the
  repository its `origin` URL names.
- A fork whose `origin` is your fork counts as another repository. Its sessions do not join the
  upstream repository's lanes, so an upstream lane can say Compass found no session for this
  while someone works on that issue in the fork.
- Compass cannot read a branch name Git would refuse, or any branch in a repository Git refuses to
  open because of its config, for example one that sets an `extensions` value Git does not know.
  In a reftable checkout (`git init --ref-format=reftable`) it reads the branch from the ref
  tables, and cannot read it when the tables are over its limits (64 tables, 4 MB for one table,
  8 MB in all), are a link, sit elsewhere because `extensions.refStorage` names a location, or use
  another hash than the repository's `extensions.objectFormat`. At Git's default block size, one
  table reaches 4 MB at somewhere around 90,000 to 120,000 refs, depending on how long the names
  are, and sooner when the reflog is long, because the same tables hold it. A linked worktree
  keeps its own small stack, so this limit is about the main checkout. Compass also cannot read
  the branch when it encounters damage in any table in the stack, since Git reads them all, or
  when a table written with a `reftable.blockSize` as large as the table holds more than about
  100,000 refs.
  When Git compacts the tables during a refresh and a table is gone, Compass reads the list once
  more (Git keeps trying for a few seconds), and says it can't tell if the table is still missing.
  Compass also cannot read the branch of any checkout, in either ref storage, whose config sets
  `extensions.compatObjectFormat`, because whether Git accepts a second object format depends on
  how it was built, or whose config Git cannot parse.
  Each open lane the checkout could name says Compass can't tell. That includes Linear lanes
  whose repository rules allow the checkout and GitHub lanes for its `origin` repository.
  If the origin is unknown or on a host other than GitHub, every open tracker lane shows
  the note.
- A branch that is itself a symbolic ref (`git symbolic-ref refs/heads/old refs/heads/b5`) is
  followed the way Git follows it, for up to four branches. Compass cannot read the branch when
  the chain loops, runs longer than Git allows, ends outside `refs/heads` or at a name Git would
  refuse, or when a loose ref file on the way is damaged, oversized or holds an object name of
  another length than the repository's. With no config at all, Compass takes the repository as
  SHA-1, as Git does. A config over the 256 KB read cap leaves Compass without the object name
  length, so it cannot read a branch whose loose ref file holds an object name, or a branch with
  no loose ref file while `packed-refs` exists. A branch with neither file is still named. A
  branch with no loose ref file is read only when `packed-refs` is absent or one Git can read, so
  Compass cannot read it when `packed-refs` is a folder, a link, over 8 MB (about 100,000 refs),
  or holds a line Git does not write there, such as a record of another object name length.
  Compass refuses old-style symbolic refs stored as symlinks and hard-linked loose refs because
  either kind of link can lead to files outside the admitted checkout. It also cannot read
  a branch whose loose ref sits in a folder your privacy settings refuse, such as a folder under
  `.git/refs/heads` matching a privacy marker or holding a marker file, as in a branch named
  `restricted/fix` with the marker
  `restricted`, or, when you list marker files, a branch folder (including `refs/heads` itself)
  holding more than 4,096 entries, which Compass will not scan for them. `git pack-refs` or
  `git gc` packs loose branches and lifts that last limit.
- A detached checkout using files storage can appear unread if someone puts a `reftable`
  entry in its Git directory. Compass checks for the entry without opening it or reading
  config. The same check protects reftable checkouts whose ignored `HEAD` file has been edited
  to hold a commit id.
- A checkout Compass cannot read at all, for example one with no `HEAD`, makes every open tracker
  lane say Compass can't tell while that session runs. Any known matches still appear.
- A session folder Compass cannot look up makes every lane the session could be in say Compass
  can't tell at every refresh, unless the [private folder rules](#private-folders) exclude it.
  An ended session can affect only lanes with a folder.
- A lane can say Compass can't tell even when the board shows no sessions. This can happen if a
  harness fails to collect, a store disappears after Compass finds it, or Compass cannot read a
  session or its workers. The same applies if an existing Goose, OpenCode or Cursor database needs
  SQLite support that Python lacks. Stores that are absent when Compass looks for them and
  readable empty stores leave this check complete.
- Compass treats a session as ended only when the board recorded its end. Under `--no-events`,
  and for harnesses that report no end, every session counts as running and joins by its
  checkout's current branch.
- These answers can change from one refresh to the next, as sessions start, stop and switch
  branches.

When Compass can verify the address, the source name or lane title opens the milestone, issue
or project on GitHub or Linear in a new tab. A Linear project milestone opens its project.
File sources stay plain text. So do tracker entries whose address is unavailable or whose
owner, repository or workspace matches a privacy marker. A marker written `owner/repository`,
such as `paper-kite/atlas`, matches that GitHub repository's links and no folder. Give it mode
`component` to match exactly that repository: in `token` or `substring` mode, `org/atlas` also
matches `my-org/atlas`. It does not hide the owner's projects; a marker on the owner's name does.

### Private folders

- `private.roots` lists folders Compass never reads.
- A private root inside a Git checkout also covers the same path in that repository's linked
  worktrees (`git worktree add`). It does not cover a separate clone.
- `private.markers` makes a folder private by its name, such as `restricted`. Each marker's `mode`
  says what must match: the whole name (`component`), one word of it (`token`) or any part
  (`substring`). A marker containing `/` never matches a folder, apart from `/` itself, which
  matches the root folder and so makes every folder private.
- If a marker matches a name in a session's recorded path, that session has no effect on any
  lane, even when a parent folder denies lookup.
- To keep a folder private in every clone, put a marker file in it and list the file's name in
  `private.marker_files`.
- Compass cannot detect health information or confidential text, so list only files you are happy
  to see on the page.

### When --diagnose refuses something

The **Plan settings** section of `--diagnose` names each source by its kind and position, and
gives the reason for a refusal. In diagnosis, `Tracker 2` identifies the second entry in the
`trackers` list. When Compass refuses the file because of one entry, the diagnosis says which, as
in `Tracker 2: branch_repos is only for Linear sources`. It names a setting by its key and never
quotes a value from your file. The board still says only that the settings are malformed. In Work map,
source numbers count entries of the same provider and kind. For file plans, diagnosis includes
missing or unreadable draft sources and refused lane folders.

When a source is still being read, fails, or reaches its item limit, **Not everything is on this
map** names the source and gives you a next step. Sources shows the same read state in brief.
The All work counts cover the items Compass read. A tracker read that stopped after 200 items
also marks its goal's counts. Open the source to see the rest of the work.

The same card names any session files Compass couldn't read. Check that Compass has read access,
then refresh. Item details show which session files were unreadable when they could affect matches.

| Refusal | Fix |
|---|---|
| `Tracker N: invalid ask_labels (a list of 1 to 32 different labels, each not blank and at most 128 characters)` | Use 1 to 32 distinct, nonblank labels of up to 128 characters each, or omit the setting. |
| `Tracker N: invalid blocked_labels (a list of 1 to 32 different labels, each not blank and at most 128 characters)` | Use the same list format as `ask_labels`. |
| `Tracker N: invalid review_labels (a list of 1 to 32 different labels, each not blank and at most 128 characters)` | Use the same list format as `ask_labels`. |
| `Tracker N: add each review label to ask_labels or remove it from review_labels` | Check the spelling and case in both lists on that source. |
| `Tracker N: invalid branch_repos (a list of 1 to 32 different owner/repo names)` | Use 1 to 32 distinct `owner/repo` names, or omit the setting. |
| `Tracker N: invalid done_when (a nonblank string of at most 128 characters on one line without control characters)` | Write the goal's completion condition on one line, or omit the setting. |
| `Tracker N: invalid issue_text (use true or false)` | Write `true` or `false` without quotes, or omit the setting to keep issue text on. |
| `Tracker N: branch_repos is only for Linear sources` | Remove `branch_repos` from that GitHub source. The same wording covers `workspace`, `project` and `milestone` on a GitHub source, and `repo`, `owner` and `status_field` on a Linear one ("only for GitHub sources"). |
| `Tracker N: Compass does not know the key "..."` | Fix the spelling of that key or remove it. Up to three keys are named, then "and N more". A key that is not plain lower-case letters and underscores, up to 24 characters, is not named: the line says `Compass does not know a key in this entry`. |
| `Tracker N: not a valid source` | Check that entry against the source examples above. |
| A file entry or label breaks a rule above | Fix the entry in `files`. |
| A goals file with step headings is malformed | Check each heading against the [step template](#add-steps-to-a-file-based-goal). Put it under its goal and use each step name once per goal. |
| A lane brief with a step is malformed | Match the `Step` value to the heading name in every goal named by `Serves`. Remove the field if the lane serves the whole goal. |
| A tracker table lacks your declared lane, title or status column, or misspells one, such as `Statuz` | Fix the header so the table has all three. |
| Adjacent tracker tables Compass cannot tell apart | Add a blank line and check both headers. |
| A repository whose Git config includes another file | Remove the include. |
| A repository that borrows another's objects (a shared or reference clone) | Run `git repack -a -d`, then delete `.git/objects/info/alternates`. |

If you use private roots or marker files, keep the parent folders of each listed file present in
the checkout, so Compass can check them.

## Optional: give each new session its lane summary

With the summary on, a Claude Code or Codex session started in a file-based lane's folder begins
with that lane's goal, state and progress in its context.

That text goes to the session's model provider and is saved in the harness's session files. Read
[what the hook sends](../../SECURITY.md#what-can-reach-into-a-session) before turning it on.

1. Install the Compass plugin in each Claude Code or Codex account that should get the summary.
   `python3` on the harness's PATH must be 3.12 or newer.
2. In Codex, trust the Compass hooks when asked. Codex skips an untrusted hook silently in
   `codex exec`, and asks again after the hook changes.
3. Add `"summary": {"enabled": true}` at the top level of `compass-plan.json`.
4. Start each session inside its lane folder, or set `COMPASS_LANE` to the lane's slug in the
   session's environment.
5. Preview what a session would get with
   [`--plan-slice`](../../HOW_TO_USE_TERMINAL.md#preview-the-plan-summary), run from the same folder.

How it behaves:

- The setting is read when each session starts, even with the dashboard down.
- Lane state and progress come from the dashboard. It saves them each time it reads the plan with
  the summary on.
- Both read **not measured** if the saved lane states are missing, more than 24 hours old or
  from different settings, or if a declared file tracker or goals file is no longer admitted.
  See [saved lane states](../../SECURITY.md#saved-lane-states-for-the-session-summary).
- To turn it off, remove `summary` or set `"enabled": false`.

<a name="turn-the-plan-board-off"></a>

## Turn off Work map

Start the dashboard with `--no-plan` and Work map is hidden for the run. Removing
`compass-plan.json` does not hide it: with no settings file, Work map stays in the page links and opens
this setup prompt, ready to copy.

[What the local plan route publishes](../../SECURITY.md#published-plan-fields) lists every field
the page can show.
