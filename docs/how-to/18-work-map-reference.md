# Work map settings reference

This page lists every setting in `compass-plan.json` and what Work map does with it. For the
steps, see [Set up Work map](17-set-up-work-map.md). Agents: read this page when you set up plan files
or when `--diagnose` refuses something.

Each item on Work map is a lane in your settings, so setting names such as `lane_folders` and
`lane_column` use that word.

## Where the file lives

- Put `compass-plan.json` in your Compass home (`~/.compass` unless you set `COMPASS_HOME`),
  outside every Git repository.
- Save it as a regular file you own, no larger than 64 KB.
- Use JSON with `"version": 1`. Compass refuses comments, duplicate keys and unknown keys.
- For a file-only plan, keep every top-level section from the
  [file example](../../compass/skills/compass/tests/fixtures/plan/stand-in.json). With a `trackers`
  list, local sections are optional. Include the settings section for each file kind you list
  under `repos`.
- A top-level `lane_folders` needs a `trackers` list.
- Listing the same tracker source twice refuses the file.

## Tracker settings

Each entry in `trackers` is one source. You can list up to 32.

| Setting | On | What it does |
|---|---|---|
| `provider`, `kind` | Every source | `github` with `milestone`, `parent-issue` or `project`, or `linear` with `project` or `milestone`. |
| `repo`, `number` | GitHub milestone and parent issue | The repository as `owner/repo`, and the milestone or issue number. |
| `owner`, `number` | GitHub project | The project's owner and number. |
| `status_field` | GitHub project, required | The `id` of the project's Status field, from `gh project field-list`. |
| `words` | GitHub project (required), Linear (optional) | Maps your status names to Work map states. See [status words](#status-words). A GitHub milestone or parent issue refuses it. |
| `workspace` | Linear, required | The workspace slug: lower-case letters, digits and hyphens. |
| `project` | Linear, required | The project's name or ID. |
| `milestone` | Linear, with `"kind": "milestone"` | The project milestone's name or ID. |
| `done_when` | Any source | Shows your sentence under Done when on the goal. Use one nonblank line, up to 128 characters, with no control characters. Omit it if you have no completion condition to list. |
| `ask_labels` | Any source | Selects labeled issues for Waiting on you. When Compass reads a newer revision of one of those issues without checking its labels and assignment, the list says tracker asks are not measured. See [Show tracker asks](17-set-up-work-map.md#show-tracker-asks). |
| `review_labels` | Any source | Marks matching asks as reviews. Each label must also be in `ask_labels` on the same source. |
| `blocked_labels` | Any source | Marks an item Blocked when a label matches exactly, including case. Same list format as `ask_labels`. |
| `issue_text` | Any source | On by default. `"issue_text": false` skips reading issue summaries and checklists for this source, and checklist counts are then unavailable. See [published plan fields](../../SECURITY.md#published-plan-fields). |
| `branch_repos` | Linear | Limits where an issue key counts as a branch match. See [Linear branch keys across repositories](#linear-branch-keys-across-repositories). |

- If two entries with current reads for the same goal, such as one project declared by name and
  by ID, give different `done_when` sentences, Work map shows the one listed first.
- An unfinished dependency appears under Waits on and leaves the item state alone.
- A verified capped read covers the first 200 source items. GitHub projects count drafts and pull
  requests toward the limit. Work map shows only issues. Linear checks the extra issue to confirm
  the source is over the limit. A failed check leaves the source unread.
- Tracker asks stay unmeasured for a capped source. A capped parent shows its direct items and says
  Compass couldn't tell how they fit into steps. Pick a smaller source to see all its work.

### Status words

- `words` takes 1 to 64 names of up to 32 characters each. Each name appears once, and case does
  not matter.
- Map each name to `not_started`, `running`, `waiting`, `blocked`, `done` or `dropped`. Work map
  shows them as Planned, In progress, Waiting on you, Blocked, Done and Dropped.
- There is no built-in mapping. Add your own name for work built and waiting to be shown, and map
  it to `done`.
- On Linear, a status you leave out falls back to its type: Backlog, Triage and Unstarted show as
  Planned, Started as In progress, Completed as Done, and Canceled or Duplicate as Dropped.
- On a GitHub project, an issue with a blank status is Planned while open and Done once completed.
- A GitHub milestone or parent issue takes no `words`. An open issue is Planned, one closed as
  completed is Done, and one closed as not planned or duplicate is Dropped.
- To find tracker statuses missing from your map, open Work map so Compass reads the trackers,
  then run `--diagnose`. Plan settings lists them under "Status not in your words map". If it says
  "Tracker statuses were not checked", check Sources at the bottom of Work map to see whether the
  read finished.
- For a plan file, run `--diagnose`. It names unmapped statuses such as "Built, not shown",
  "QA 2" and "Won't fix".
- Compass [checks status names](../../SECURITY.md#plan-settings-and-source-admission) before
  showing them. It can show both "Docs Basic JavaScript" and "Docs-Basic JavaScript". If you
  see "Status not recognised" in place of a name, check the listed tracker or file line.
  Remove any private information from the name. The JSON report gives this advice in
  `plan.status_help`.

### Issue text and Done when

- An item's details show its issue's first paragraph and a Done when checklist.
- The checklist is the first task list under a heading that starts with Done when, in any case, or
  else the first task list in the body. Only `- [ ]` and `- [x]` lines count.
- When the checklist runs past 20 lines, a notice takes its place, because a partial list would
  count as complete.
- A tracker step's Done when is the line starting with Done when in its milestone's description,
  or, for a parent-issue step, in that sub-issue's body. Without one, it is the first sentence.
- The length caps and the masking are in [published plan fields](../../SECURITY.md#published-plan-fields).

## What Sources can say

Sources sits at the bottom of Work map, one row per source. When a source is still being read,
fails, or stops at 200 items, a card at the top, Not everything is on this map, names it with a
next step. All work says its counts cover the work Compass read. The same card names session
files Compass couldn't read. Check that Compass has read access, then refresh. For incomplete
matches, items without a known session say Can't tell which sessions.

If a repository label looks like a path, Sources uses the repository's position in the settings.
A file label that looks like a path falls back to the file kind and position.

A goal whose step placement could not be verified keeps its available items in a direct list.
Its explanation says Compass couldn't tell how the items fit into steps.

| Sources says | What to do |
|---|---|
| Reading… | Wait for the next refresh. |
| The GitHub CLI is unavailable. (or the Linear CLI) | Install it, then run `--diagnose` to check that Compass can find it. |
| Sign in to GitHub with your GitHub CLI. (or Linear) | Run `gh auth login --hostname github.com`, or sign in with the `linear` CLI. |
| Sign in to the declared workspace with your tracker CLI. | Sign in to the workspace named in `workspace`, or fix the slug. |
| Set a default team in your tracker CLI. | Set a default team in the `linear` CLI. |
| The source is missing or unavailable to your account. | Check the number or name, and that your login can see it. For a GitHub project, check the scope in `gh project --help`. |
| GitHub is limiting reads, did not answer in time, returned an incomplete read, or its reply could not be read (or the same for Linear) | Wait for a later refresh. If it stays, run the CLI yourself to see its error. |
| The GitHub CLI could not read the source. (or the Linear CLI) | Run the CLI yourself to see its error. |
| Read · stopped at 200 items | Counts cover the first 200 source items. The goal says whether that part of a project yielded no issues. Open the source for the rest. |
| Tracker reads are off. | Compass was started with `--no-plan-trackers`. |
| The last read is out of date. | Wait for the next refresh, or check the CLI if it stays. |
| The file is missing, the branch is missing, or the file is not on the branch | Commit the file to the branch named in `ref`, or fix the path. |
| The source did not have the expected format. | Match the file's template, then run `--diagnose`. |
| Compass did not recognise a status the source needs. | Add the word to that file kind's `words`, such as `tracker.words`. |
| The file is larger than Compass reads, or has more rows than Compass reads | Split the file, or list fewer rows. |
| Marked private. | A private root or marker covers the file. |
| Git reads are off. | Compass was started with `--no-git`. |

## Files to read

Under `repos`, Compass reads only the files you list, as committed on the local branch you name.
It never reads uncommitted edits or fetches from a Git remote.

| You write | Work map shows it as |
|---|---|
| `"plan/parts.md"` | its kind and position, such as `inventory 2` |
| `{"path": "plan/parts.md"}` | the same |
| `{"path": "plan/parts.md", "label": "Spare parts"}` | `Spare parts` |

A label has at most 40 characters and no slash. It can't repeat a file's name or path, or a name
Work map would give, such as `inventory 2`, and it must differ from every other label in the same
repository.

## Item state from a tracker table

A tracker table is a Markdown table in one of your plan files. Each item takes its state from the
one row that names it.

- Add a column that holds each item's brief slug, and name its header in `tracker.lane_column`.
- Put exactly one slug in each cell of that column.
- Map each status word you use to one of `not_started`, `running`, `waiting`, `blocked`, `done` or
  `dropped`. Work map shows them as Planned, In progress, Waiting on you, Blocked, Done and Dropped.
- Once you declare `tracker.lane_column`, every tracker table must have that column exactly once.
  A table with none of your declared headers is ignored.

An item reads as not measured when no row names it, when two rows name it, or when a cell such as
`hull, paint` or `hull.` mentions it. Such a cell counts against every item it mentions.

Work map counts the items with a measured state. Dropped items and items without a measured state
stay visible and are left out of progress. When a source could not be fully read, All work names
that limit. Declared design, tracker and diagram files appear in their own sections below Goals.

## What an item says about its sessions

An item's details say what Compass could find out about its sessions:

| The item says | Because |
|---|---|
| Compass found no session for this | The item has a usable folder, or Compass read a branch that could have named its issue. No session matched, and none that could still match is unresolved. A branch such as `main` counts as evidence without naming any issue. |
| Compass can't tell which sessions work on this | Compass could not read a session store, or could not place a session that might belong here. When it already knows of a session, the item's details list that session and say "Other sessions may also work on this" instead. |
| Sessions not checked yet | The board has yet to publish its sessions or catch up with a confirmed match, or no sessions are listed and Compass has no confirmation that it checked them. |

Compass can't tell when:

- the item has no usable folder or branch evidence, or its tracker sources disagree about which
  issue it serves;
- a running session outside the item folders could be on its branch, or has no recorded working
  folder, which could put it on any item Compass can match;
- the newest session list, from the default view or All sessions, whichever refreshed last, is
  missing a session from the other view's last refresh;
- Compass had trouble reading a harness's sessions. A store that Compass finds and then misses
  or sees replaced leaves a gap for that refresh. The next refresh can settle the item if the
  store is gone or readable. A collector failure, an unreadable session or worker, or missing
  SQLite support for a Goose, OpenCode or Cursor database can also leave a gap. The item can
  show this gap even when the board shows no sessions. Stores already absent when Compass looks
  and readable empty stores leave no gap.
- the default view left out a session that went quiet before its time window and has no recorded
  end, which happens more often with `--no-events` or a harness that reports no session ends;
- an old Antigravity or Cursor worker's session, or when it last wrote, cannot be confirmed. A
  visible parent session or a confirmed end settles it;
- a session folder Compass cannot look up could be in the item, at every refresh, unless your
  [private folder rules](#private-folders) exclude it. An ended session affects only items with a
  folder;
- the repository layout cannot be verified, such as a linked worktree's shared Git directory, or
  the session sits inside a linked worktree's Git metadata folder.

On item rows, "No session found" and "Sessions not checked yet" are notes for open work.
A Done or Dropped item shows its known session links and none of these notes. Its row can
still say "Can't tell which sessions". An open ask linked to an item can also say when
Compass can't tell which sessions work on it.

## What Compass reads from Git

- Compass reads the checkout's `HEAD` (in a reftable checkout, its ref tables), the branch's
  own ref, to follow it when it is a symbolic ref, and its `origin` setting and any `insteadOf`
  rewrite in its own Git config and worktree config.
- It reads them only for folders your privacy settings allow, and runs no Git program.
- A bare repository has its own branch and remote, even inside another checkout. Compass checks
  `safe.bareRepository` in Git's system, global and command configuration before using a bare
  repository it found by walking up from a session folder. If the setting is `explicit` or
  Compass cannot determine it, the bare repository supplies no branch or remote evidence and
  affected items may say Compass can't tell.
- For a linked worktree, Compass checks the layout of its shared Git directory.
- The remote stays in memory. A session explanation can show a matched branch after Compass checks
  it for private paths, masks links and credentials, and caps its length.
- `--no-git` stops these reads.
- [The session join](../../SECURITY.md#plan-session-join) lists every read and its cap.

## Linear branch keys across repositories

Without `branch_repos`, a Linear key counts in any repository. A session on `eng-12-fix` in another
organization's repository joins your ENG-12 item. With the list:

| The checkout's `origin` | The key in its branch |
|---|---|
| A listed repository on github.com, in any case | Names its item. |
| Another repository, or no `origin` | Names nothing for this source. |
| A repository Compass cannot place, such as an SSH host alias | Makes the item say Compass can't tell, as does a branch Compass could not read. |

- Compass reads only `origin`, so if you work from a fork, list the fork too.
- Use 1 to 32 `owner/repo` names, with no name repeated in any case. Only Linear sources take it.
  Otherwise `--diagnose` says `Tracker N: invalid branch_repos`. Leave it out and keys count
  anywhere.
- When two Linear sources read the same issue, such as a project and one of its milestones,
  Compass combines their lists. If either has no `branch_repos`, the key counts in any repository.
- Declare each project once, by name or by ID. When one project is declared twice, only the newer
  read's list applies.
- Unless the item has a folder, it cannot say Compass found no session until a session in one of
  the listed repositories has been checked.
- Compass reads the list from your settings file and never publishes it.

<a name="branch-matching-limits"></a>

## Branch matching limits

Common cases first:

| Situation | What happens |
|---|---|
| A number that starts a part of the branch means something else | In the item's repository, `2024-cleanup` names #2024 and `deps/3-bump` names #3, if those are items. `py-312` or `node-18` reads as a Linear key, and names an item only if your project has that exact issue. |
| A session on a branch that names no issue, such as `main` | It is not evidence that nobody works on an item, so an item no other checkout settles says Compass can't tell. Name the issue in a prompt, [as the setup guide shows](17-set-up-work-map.md#linking-sessions-to-lanes), or use `lane_folders`. |
| A Linear key in someone else's repository | Without `branch_repos`, the session joins your item. [List your repositories](17-set-up-work-map.md#limit-linear-branch-keys). |
| You work in a fork | The fork counts as another repository, so an upstream item can say Compass found no session for this while you work on its issue. |
| `origin` on a host other than github.com, such as `git@github-work:owner/repo.git`; an `insteadOf` rewrite in the checkout's config that could move it; or a rewrite, include or `origin` Compass cannot parse | Compass does not know the repository. A branch naming a GitHub issue number makes the GitHub items with that number say Compass can't tell, and every other item the branch names too. If the branch could not be read, every GitHub item says it. A branch naming no issue, such as `main`, changes nothing. |
| An `insteadOf` rewrite in your global or system Git config | Not seen. The checkout counts as the repository its `origin` URL names. |
| A source has `branch_repos`, and Compass cannot place a checkout | That source's items say Compass can't tell when the branch names their key or could not be read. |
| A harness that reports no session ends, or `--no-events` | Compass treats a session as ended only once the board records its end, so every session counts as running and joins by its checkout's current branch. |
| Sessions start, stop and switch branches | Answers can change from one refresh to the next. |

A folder in `lane_folders` wins over the branch, so it settles most of these.

### Rare Git setups

Each of these leaves Compass unable to read the checkout's branch or to name its repository. When
the branch is unread, each open item the checkout could name says Compass can't tell: Linear items
whose repository rules allow the checkout, and GitHub items for its `origin` repository. If the
origin is unknown or not on GitHub, every open tracker item shows the note. Known matches still
appear.

| Setup | What Compass cannot read |
|---|---|
| A remote Git would refuse to load: any remote, not only `origin`, with an invalid `fetch` or `push` refspec, a boolean such as `mirror` that is not one, or a key written without `=`, or an `origin` URL that is not valid text | The repository. Git would fetch from nowhere, so naming one would be a guess. |
| A refspec written in quotes or with a comment, or a boolean written as a number other than a plain `0` or `1` | The repository, though Git reads it. Git writes a quoted refspec itself for a branch or remote whose name has `#`, `;` or `"`, such as a `--single-branch` clone of `fix#12`. |
| An older `remotes/origin` or `branches/origin` file in the Git folder | The repository, even if the config names an origin. Compass looks for the file and does not read it. |
| A bad value in your global Git config, or outside `[remote]`, such as `core.bare = maybe` | Nothing: Compass does not check these, so the repository stays named though Git refuses it. |
| A branch name Git would refuse, a config Git cannot parse, or a config Git refuses to open, such as one with an `extensions` value Git does not know | The branch. |
| A config that sets `extensions.compatObjectFormat`, in either ref storage | The branch, because whether Git accepts a second object format depends on how it was built. |
| A reftable checkout (`git init --ref-format=reftable`) over its limits: more than 64 tables, 4 MB for one table or 8 MB in all | The branch. At Git's default block size one table reaches 4 MB at about 90,000 to 120,000 refs, sooner with a long reflog. A linked worktree keeps its own small stack, so this is about the main checkout. |
| Reftable tables that are a link, sit elsewhere because `extensions.refStorage` names a location, use another hash than `extensions.objectFormat`, or are damaged anywhere in the stack | The branch. Git reads every table, so Compass does too. |
| A reftable table written with a `reftable.blockSize` as large as the table, holding more than about 100,000 refs | The branch. |
| A reftable table removed while Git compacts the stack | Compass reads the list once more, where Git keeps trying for a few seconds, and says it can't tell if the table is still missing. |
| A branch that is a symbolic ref (`git symbolic-ref refs/heads/old refs/heads/b5`) whose chain loops, runs past four branches, ends outside `refs/heads` or at a name Git would refuse, or passes a loose ref file that is damaged, oversized or holds an object name of the wrong length | The branch. Compass follows a chain the way Git does. |
| A config over the 256 KB read cap | A branch whose loose ref file holds an object name, or a branch with no loose ref file while `packed-refs` exists, because Compass cannot tell the object name length. A branch with neither file is still named. With no config at all, Compass takes the repository as SHA-1, as Git does. |
| A `packed-refs` that is a folder, a link, over 8 MB (about 100,000 refs), or holds a line Git does not write there, such as a record of another object name length | A branch with no loose ref file. |
| An old-style symbolic ref stored as a symlink, or a hard-linked loose ref | The branch. Either link can lead to files outside the checkout. |
| A loose ref in a folder your privacy settings refuse, such as `restricted/fix` with the marker `restricted`, or a folder holding a marker file | The branch. |
| With marker files listed, a branch folder (including `refs/heads`) holding more than 4,096 entries | The branch, since Compass will not scan that many for markers. `git pack-refs` or `git gc` packs loose branches and lifts the limit. |
| A detached checkout using files storage with a `reftable` entry in its Git directory | The branch. Compass checks for the entry without opening it or reading config. The same check protects a reftable checkout whose ignored `HEAD` file was edited to hold a commit id. |
| A checkout with no `HEAD`, or one Compass cannot read at all | Anything. Every open tracker item says Compass can't tell while that session runs. |

## Private folders

- `private.roots` lists folders Compass never reads.
- A private root inside a Git checkout also covers the same path in that repository's linked
  worktrees (`git worktree add`). It does not cover a separate clone.
- `private.markers` makes a folder private by its name, such as `restricted`. Each marker's `mode`
  says what must match: the whole name (`component`), one word of it (`token`) or any part
  (`substring`).
- A marker containing `/` never matches a folder, apart from `/` itself, which matches the root
  folder and so makes every folder private.
- If a marker matches a name in a session's recorded path, that session has no effect on any item,
  even when a parent folder denies lookup.
- When permissions stop a folder lookup, Compass can also check folders it can reach through
  symbolic links and the remaining names in the target text it could read. It follows up to 40
  links for this check. A matching name excludes the session. If the check leaves the folder
  unknown, items that could match the session say Compass can't tell.
- To keep a folder private in every clone, put a marker file in it and list the file's name in
  `private.marker_files`.
- With private roots or marker files, keep the parent folders of each listed file present in the
  checkout, so Compass can check them.
- Compass cannot detect health information or confidential text, so list only files you are happy
  to see on the page.

## Links and privacy markers

- When Compass can verify the address, a source name or item title opens the milestone, issue or
  project on GitHub or Linear in a new tab. A Linear project milestone opens its project.
- File sources stay plain text. So do tracker entries whose address is unavailable, or whose owner,
  repository or workspace matches a privacy marker.
- A marker written `owner/repository`, such as `paper-kite/atlas`, matches that GitHub
  repository's links and no folder. Give it mode `component` to match exactly that repository: in
  `token` or `substring` mode, `org/atlas` also matches `my-org/atlas`.
- A marker on a repository does not hide the owner's projects. A marker on the owner's name does.
- [The host rule](../../SECURITY.md#tracker-links) says which addresses Compass accepts.

## When --diagnose refuses something

The Plan settings section of `--diagnose` names each source by its kind and position, and gives the
reason for a refusal.

- `Tracker 2` is the second entry in `trackers`, counting every entry. On Work map, Sources numbers
  sources per provider and kind instead.
- When one entry is refused, the line names it, as in
  `Tracker 2: branch_repos is only for Linear sources`.
- It names a setting by its key and never quotes a value from your file.
- Work map itself says only that the settings did not have the expected format.
- For file plans, it also lists missing or unreadable draft sources and refused item folders.

| Refusal after `Tracker N:` | Fix |
|---|---|
| `invalid ask_labels`, `invalid blocked_labels` or `invalid review_labels` | Use 1 to 32 distinct, nonblank labels of up to 128 characters each, or omit the setting. |
| `add each review label to ask_labels or remove it from review_labels` | Check the spelling and case in both lists on that source. |
| `invalid branch_repos` | Use 1 to 32 distinct `owner/repo` names, or omit the setting. |
| `invalid done_when` | Write the goal's completion condition on one line of up to 128 characters, or omit the setting. |
| `invalid issue_text (use true or false)` | Write `true` or `false` without quotes, or omit the setting to keep issue text on. |
| `branch_repos is only for Linear sources` | Remove it from that GitHub source. The same wording covers `workspace`, `project` and `milestone` on a GitHub source, and `repo`, `owner` and `status_field` on a Linear one ("only for GitHub sources"). |
| `Compass does not know the key "..."` | Fix the spelling of that key or remove it. Up to three keys are named, then "and N more". If any unknown key is not plain lower-case letters and underscores, up to 24 characters, none is named and the line says `Compass does not know a key in this entry`. |
| `not a valid source` | Check that entry against the examples in [Set up Work map](17-set-up-work-map.md#set-up-a-github-plan), and `words` against [status words](#status-words). |

| Other refusal | Fix |
|---|---|
| A file entry or label breaks a rule above | Fix the entry in `files`. |
| A goals file with step headings is malformed | Check each heading against the [step template](17-set-up-work-map.md#add-steps-to-a-file-based-goal). Put it under its goal and use each step name once per goal. |
| An item brief with a step is malformed | Match the `Step` value to the heading name in every goal named by `Serves`. Remove the field if the item serves the whole goal. |
| A tracker table lacks your declared lane, title or status column, or misspells one, such as `Statuz` | Fix the header so the table has all three. |
| Adjacent tracker tables Compass cannot tell apart | Add a blank line and check both headers. |
| A repository whose Git config includes another file | Remove the include. |
| A repository that borrows another's objects (a shared or reference clone) | Run `git repack -a -d`, then delete `.git/objects/info/alternates`. |
