# Security: Work map reads

This page is part of Compass's [security policy](../../SECURITY.md). It holds the sections on the
Work map: its settings, the reads of committed files, GitHub and Linear, and the fields it
publishes. They moved here whole from SECURITY.md, which keeps the invariants, the accepted
exposures, the summary of what launches and what sends, and how to report a vulnerability.

### Plan settings and source admission

Compass looks for one hand-written JSON file, `compass-plan.json`, in the Compass home. It reads
up to 64 KiB from an owned regular file with a single hard link. A Git checkout or bare repository
in its ancestry refuses the read. Missing settings leave the plan unconfigured. Duplicate keys,
unsupported versions, unknown fields and invalid declarations refuse the whole file. Compass
leaves the settings file untouched. The agent summary setting defaults to off. The SessionStart hook reads that
setting independently of the dashboard process.

A GitHub or Linear tracker entry may include a `done_when` sentence you write. Use one nonblank
line of up to 128 characters with no control characters. An invalid value refuses the settings
file. `--diagnose` names the entry and the `done_when` field and leaves out the rejected text.

For file sources, the settings name each repository, its local branch, an optional draft branch
and the exact tree paths for each file. A file may also carry a short label of up to 40 characters,
which Work map shows in place of the file's kind. A label holds no slash or backslash, nor a character that looks
like one, no invisible or format character and no spacing other than a plain space. It cannot
repeat a declared file's name or path, in any case, or a name the page gives a file without a
label, such as `inventory 2` or `draft`. Two files in one repository cannot share one, so a path
never stands in for a label. They also name one event log and one flat lane-brief folder with a filename
template. A folder map can name the working folder for each lane. Settings with tracker
declarations can include a top-level `lane_folders` map keyed by stable published lane ID.
Compass checks that folder's metadata under the same privacy rules and records its
normalised path, device and inode. It reads no files from the working folder for that lookup.

The log is capped at the configured limit of up to 1 MiB. Compass counts and discards lines that
fail the configured template or ask and answer ordering. It retains open asks and their supplied
timestamps. Unread logs have no rejected-line count. Each brief is capped at 64 KiB. The folder
scan checks at most 4,096 names and admits at most 200 matching names, subject to a lower
configured cap. The templates use literal tokens and bounded named fields.

The local reader checks the device and inode of each parent directory against the declared
private roots. It checks each directory name's NFC-normalised, casefolded text against the declared
markers. A marker can match a whole name, a token split at hyphens, underscores, periods or spaces,
or a substring. A marker containing `/` never matches a directory name, apart from `/` itself, which matches
the root folder and so makes every folder private; otherwise it can match only a tracker link's
`owner/repository`. Homoglyphs remain distinct. A configured marker filename can also mark any parent
directory. Compass checks for an exact match and scans up to 4,096 directory entries for an
NFC-normalised, casefolded match. It checks the name without reading the entry. An unreadable
scan or one that exceeds the cap refuses the source. Within one read of the plan, Compass keeps
each folder's scan result by the folder's device, inode, modification time and change time, so
an unchanged folder is scanned once; adding, renaming or removing any entry changes those times
and the folder is scanned again. The exact marker names are looked up on every check. A marker
created within one tick of a coarse filesystem clock after a scan may go unseen until the next
read. A private root that cannot be listed (mode 111 or 000, say) is identified from its
metadata, so the settings still load and a source beneath it is refused as private. Any other
directory that cannot be opened refuses the source as unreadable. The SessionStart summary
admits the settings as a board with Git reads on does, without running Git, so it never reads
settings that board refuses.

The local reader uses held POSIX directory descriptors and refuses directory and file symlinks,
apart from the root-owned macOS ancestor aliases for `/tmp`, `/var` and `/etc`. The identity checks
cover the target ancestry of those aliases too. The leaf must be an owned regular file with one
hard link. Compass checks its identity again after opening and reads under the byte cap. It
compares the open file's device, inode, mode, size, link count, modification time and change
time before and after the read, and refuses a file that changed while it was read. That refuses
a same-size rewrite in place, which could otherwise mix the old and new contents. A rewrite that
finishes within one tick of a coarse filesystem clock keeps the same times and is not detected,
and neither is a write through a shared memory mapping that does not update the file's times.
Platforms without the guarded traversal refuse the read.

`--no-plan` skips plan settings, sources and working-folder capture for the run. `--diagnose` reports the settings path,
each source by kind and position, and its refusal reason if any. It reports counts for private
roots and markers, rejected log lines when the log was read, and goal and lane link mismatches
when both inputs were available, including brief references to missing goals. Diagnostics
can name an unknown status of up to 32 characters from a tracker or inventory file. It uses the
same status screen as GitHub and Linear sources, described below. An unknown word that fails the
screen appears as `Status not recognised`.

For a GitHub project or Linear source, the board saves the status names absent from the source's
`words` map in `compass-plan-tracker-status-N.json` in the Compass state home, where `N` is the
source's position in `trackers`. The record holds up to 20 distinct screened words, whether the
list was capped, the read time and the settings file's SHA-256 digest. A label may have up to
64 characters and must contain a letter. It may use combining marks, spaces, commas, apostrophes,
hyphens and up to three consecutive digits. The screen refuses credentials, token-shaped strings,
URLs, controls and invisible formatting. A recognised credential shape still rules out the
whole label when a hyphen joins it to another word. Compass checks for flags such as
`--password` and `--api-key` even when the two hyphens touch the preceding word. The
check recognises mixed case, long s and dotted or dotless i in flag names. It also
rules out a label where such a flag is followed by punctuation and a word, such as an
unclosed quote or a leading comma, because the value is not always one the redactor
can recognise.

Compass also checks for credential cues in any letter case, even when the usual redaction
finds nothing to mask. A password preceded by `login` or `machine` and a name rules out the
label. Spaces and hyphens can separate the parts of `login` or `machine` entries and
the two words in `default password`. After `Basic`, `Token`, `Bearer`, `NTLM`, `Negotiate`
or `Authorization`, Compass names the label only when a single lowercase word of up to
15 letters follows, as in `Token review`.
Any other value after those cues rules out the label, except after `Basic` as described next.
A space or hyphen can join `Basic` or `default password` to a prefix containing a letter.
Only one word may follow that cue.
It must have fewer than 16 letters, with at least two lowercase letters after each capital.
A digit, punctuation mark, hyphen or second word rules it out. So does a word that decodes
from base64 to bytes containing a colon. If a word after `Basic` ends one character
past a group of four, Compass checks the complete groups for that colon. It still names
`Basic setup`. After `Basic`, Compass also withholds any word with a capital that
round-trips through base64, even without padding. A `machine`, `login` or `account` anywhere
before `default password` rules out the label, because a netrc file writes a password that way.

Compass names `Docs Basic JavaScript`, `Docs-Basic JavaScript`, `Needs-default-password Reset`
and `Authorization pending`. A password that looks just like an ordinary word can still
appear. The checks also withhold some ordinary names, such as `Token Review` with a capital,
an eight-letter word such as `Docs Basic Tutorial`, and `default password reset` with
nothing before it. Keep private information out of status names. Compass stores a refused
name as `Status not recognised`.

The file contains no other tracker fields. After a complete read, the board takes the state
home's `compass-plan-tracker-status.lock` and checks the current settings digest before atomically
replacing the owner-only file (`0600`, at most 64 KiB). Failed or incomplete reads leave it in
place. Diagnosis reads the file locally when its digest matches the current settings.
If any saved name fails the current screen, diagnosis skips the entire record and reports
`Tracker statuses were not checked`. At 30 seconds the report shows the read as stale
with its age. The file stays on disk until replaced
or removed. `--forget` clears all 32 numbered slots, including files from removed sources. The
lock file holds no tracker data and stays in place.

A refused tracker entry is named by its position. An unknown settings key in it is named only when
it is plain lower-case letters and underscores, up to 24 characters (at most three keys, then a
count), never a value. Digits are refused because a lower-case hex key would otherwise pass.

An optional tracker lane column names the lane a row belongs to. Tracker column names with
leading or trailing spaces refuse the settings file. Compass strips the declared decorations from
a lane cell and folds its case when the tracker folds status words. A cell of at most 512
characters that fits the lane ID rule names that lane, and credential redaction checks it both
before and after folding, because some credential shapes are case-sensitive. Any other cell names
no lane. Each lane-ID-shaped word in it, read after credentials are masked, makes that lane
ambiguous, so the lane is not measured. Once the column is declared, every tracker table must have
it exactly once; a table that lacks or repeats it makes the tracker source malformed. So does any
table whose header names the declared title or lane column but lacks the status column, and so do
adjacent tables a header row cannot separate. A table with none of those columns is ignored. The lane
cell itself is never published.

### Plan reads of committed files

Compass checks the declared repository and each tree path's parent directories at settings load
and at read time. It checks held directory identities, name markers and marker files. A declared
private root below the repository also covers its relative tree prefix if it later disappears
from the checkout. When private roots or marker files are configured, a missing checkout parent
refuses the read.

Linked worktrees of one repository share its committed files, so a private root covers the same
tree path in all of them. At settings load Compass finds every Git checkout holding each private
root, including one around a nested repository, and each checkout's common Git directory. A
declared repository with the same
common directory, whether it is the main checkout or another linked worktree, refuses that tree
path. A private root that is a whole checkout refuses every checkout of the repository. A
separate clone has its own Git directory and keeps its own private roots, so declare a private
root in each clone, or use a marker file, which travels with the committed tree. A private root
Compass cannot enter at all (mode 000, say) is not checked for being a checkout itself, though
a checkout above it still is. If the Git directories of a checkout holding a private root
cannot be identified, the settings refuse with `could not identify a private root`.

Git starts in the repository folder by its path, so immediately before and after each Git
command Compass walks that path again from the filesystem root. Every folder on the way must
not be a symbolic link and must pass the private root, marker and marker file checks, and the
path must still reach the folder Compass holds open. A change before dispatch refuses the read
and Git is not run. A change during the command discards its output if it is still there when
Git returns. A folder moved or linked away and back within one Git command goes undetected.

Compass refuses a repository whose Git would read configuration or objects from outside it. It
finds the repository's Git directory (its `.git` folder, or the folder a linked worktree's or
submodule's `.git` file names) and the common Git directory that folder names, through the same
guarded walk as the checkout. A link anywhere on those paths, or a private or marked folder,
refuses the repository. So does a `.git` file that does not start with `gitdir: `. A checkout
that holds `HEAD`, `objects` and `refs` entries beside its `.git` entry is refused as
unreadable, because Git reads such a folder as a bare repository when its `.git` entry is not a
valid one. A relative `gitdir:` path that climbs through a folder the user does not own, such as
`/tmp`, is refused as unreadable too. Compass then reads the common directory's `config` and the Git directory's
`config.worktree`, up to 256 KiB each, and refuses the repository with `repository config
includes another file` when either has an `[include]` or `[includeIf]` section. The check
follows Git's config grammar for comments, quoted values and continued lines, and refuses a
file it cannot read that way. A line in `objects/info/alternates` or
`objects/info/http-alternates` that is not empty and does not start with `#` refuses it with
`repository borrows another object store`, as does a shared or reference clone. A carriage
return counts as part of a line, as it does to Git. The same reason refuses a symbolic link
among the direct entries of `objects`, `objects/info` and `objects/pack` (a linked fan-out
folder or pack, for instance), up to 16,384 entries each, and, before each Git command, a linked
loose object file for any object ID the command names. A hard-linked object is the repository's
own copy and is allowed. These checks run at settings load and again before and after
each Git command. The common directory must also stay the one found at load. A config file
changed and restored within one Git command goes undetected. Compass verifies the repository root with
`rev-parse --show-prefix` and resolves one exact `refs/heads/<name>` to a commit using
`for-each-ref`. Tags, remote refs and symbolic branch aliases cannot supply the tip.

For each allowed path, `ls-tree -z` lists the immediate entries of each parent directory on the
target commit, including the repository root. Compass checks up to 4,096 entries per directory
for an NFC-normalised, casefolded match to a configured marker filename. It uses the same check
on draft branches. A marker match, unreadable listing or listing over the cap refuses the source
before any file content read. For a path that passes, `ls-tree -l -z <commit> -- <path>`
returns the mode, object ID and size.
Compass uses `cat-file blob <id>` only for the exact named entry, with a regular mode and a size
of at most 256 KiB. Only content at the admitted tips reaches the plan reader. A source that is
unavailable or malformed contributes no rows. A failure leaves other sources readable.

For Markdown dates, Compass runs `-c mailmap.file= -c color.ui=never -c blame.coloring=none
blame -s -l --first-parent --root
--no-ignore-revs-file --no-textconv <tip> -- <path>` after the file passes those checks.
`--no-ignore-revs-file` clears the ignore-revs files a repository config names, and the empty
`mailmap.file` stops Git opening a configured mailmap file. Measured on Git 2.54 and 2.56: an
empty `blame.ignoreRevsFile` override or an empty `--ignore-revs-file` argument still read the
configured file. Short blame prints full commit IDs, line numbers and the
current tip's lines, with an original filename column when it follows a rename. Compass
discards filenames and line text in the Git reader. Git compares older versions
internally and returns no older content, authors or commit messages.

For those IDs and for the tip of a draft branch with proposed items, Compass reads only commit
IDs and committer timestamps using `-c mailmap.file= log --no-mailmap --no-walk=unsorted
--format='%H %ct' --no-patch --no-show-signature --no-decorate --no-notes <ids> --`. Each call takes up to 64 validated IDs.
Blame and its timestamp lookups share a deadline. A failed attribution leaves the item undated.
The per-file cache holds only line timestamps, keyed by repository, ref, tip and path. Compass
still checks admission and reads the current file on a cache hit. Shallow repositories can
attribute a line to the oldest locally available commit. Deepening a shallow repository at the
same tip may leave that date cached until eviction or restart.

Compass reports whether it could compare each eligible draft source, including comparisons
with zero proposals. An unreadable primary file cannot establish a proposal for that path.
An item unique to an admitted local draft branch takes that tip's date. Published goals carry
the proposal label only. JSON inventory rows
have no line attribution. The lane briefs and log items use times from admitted log lines.
An untimestamped line contributes no time.

Each command uses the resolved executable, disables fsmonitor and hooks, and passes
`--no-optional-locks`. Compass strips inherited `GIT_*` variables and `XDG_CONFIG_HOME`, and
sets `GIT_CONFIG_NOSYSTEM=1` and `GIT_CONFIG_GLOBAL=/dev/null`, so the system and user Git
configuration files and their includes are not read. Git versions before 2.32 ignore
`GIT_CONFIG_GLOBAL`, so Compass also sets `HOME` to `/dev/null`, where those versions find no
user configuration file either. It also sets `GIT_NO_REPLACE_OBJECTS=1`, `GIT_LITERAL_PATHSPECS=1`, `GIT_TERMINAL_PROMPT=0` and
`GIT_NO_LAZY_FETCH=1`. An empty `GIT_ALLOW_PROTOCOL` also prevents transport on older Git versions.
`GIT_CEILING_DIRECTORIES` stops discovery at the declared repository's parent. Tip resolution and
each file read have their own timeout. For `GET /api/plan`, all Git commands also share one
monotonic deadline of ten seconds. Each command has a 64 KiB stderr budget. Stdout has a 32 KiB
budget for short metadata, 8 MiB for marker directory listings, 256 KiB for a blob and 32 MiB
for blame. Compass reads both streams through pipes with fixed kernel buffers and stops the
process group if either stream exceeds its budget. It creates no output files. Cleanup gets up
to 250 milliseconds beyond the shared deadline. Output that arrives after the deadline is
discarded. An oversized capture makes that Git read unreadable. A failed date lookup leaves the
item undated. `--no-git` stops these commands while leaving the brief and log readers available.
`--no-plan` disables the entire plan read. Native Windows refuses Plan settings before any of
these commands run. See [platform-specific behavior](../../COMPATIBILITY.md#platform-specific-behavior).

### Plan reads from GitHub

A direct loopback Plan fetch, including an automatic refresh, can schedule one read per
declaration in `compass-plan.json`. Compass runs the resolved CLI off the request thread with
closed input and a private working folder. Up to four sources run at once. Each membership
read has an eight-second deadline, at most 32 commands and a 1 MiB combined output budget. Per command,
stdout is capped at 256 KiB and stderr at 8 KiB. Diagnosis and SessionStart start no tracker
process.

For GitHub, `gh` contacts GitHub.com using the login it stored for that host. Compass holds no
tracker credentials and removes inherited GitHub token variables from the child's environment.

The queries read the declaration's source and its issue membership. They use IDs, numbers,
titles and URLs, issue state and close reason, issue update times, milestone due dates, project
field IDs and names, selected status values, and pagination totals and cursors. After reading
project membership, Compass uses an optional paginated query for each issue's milestone number,
title, URL and due date. The issue identities must match the membership read, and a milestone URL
must name its issue's repository. A parent issue read requests direct sub-issue child counts and
pages one level of children. It can show up to 200 items, including direct sub-issues with no
children. If Compass cannot verify milestone or child membership within the read budgets, the
original flat list stays available. When pagination proves there are more than 200 source items,
Compass retains the first 200 only after validating their membership. In a project, the limit
covers source items, and only issues from those items become lanes. Capped membership leaves
tracker asks unmeasured.

After step membership is verified, Compass can read each project's used milestone through the
milestone REST endpoint or each parent step's body through a separate issue query. The REST
endpoint returns its standard response, including a description if one exists. These optional
reads share the source's command, time and byte budgets. Failed or oversized completion reads leave
their step's completion text empty. Compass does not query issue comments.

Once membership is established, optional GitHub queries read issues in batches of up to 20.
For sources with `ask_labels`, the ask query comes first and reads label names, assignee logins
and the signed-in account's login. Sources with `blocked_labels` get a separate label-only read
before the blocker query. The blocker query reads the node ID, repository, repository visibility,
issue number and URL for each blocker. These reads come before optional step descriptions. Each set
of labels or assignees must be complete and hold at most 20 entries per issue. The queries ask
for up to 21 entries to detect overflow. They share the command, time and byte budgets with
membership, which stays readable when an optional read fails.
After membership is available for publication, an enabled source requests issue bodies in batches
of up to 20. Compass checks the node ID, issue address and update time against membership.
The follow-up has its own eight-second deadline, 32-command allowance and 1 MiB output budget.
The same per-command capture bounds apply. Compass holds only the filtered excerpts in memory
for each source, keyed by issue ID and update time. It drops entries when membership or a
revision changes, and clears them when settings change. A failed batch leaves its text unavailable
and other verified batches usable. Text publishes only with current membership at the same revision.
Compass compares the label names and logins locally. It keeps the normalized viewer comparison
key, label names and whether each issue is open and assigned to that account in the in-memory
result so it can compare observations across sources. Publication drops logins and raw provider
IDs. A matching configured label can appear in an item reason. The links it publishes are rebuilt
from the validated repository, owner and number under the [host rule](#tracker-links). Compass
checks the URL GitHub returns and builds its own.

The CLI writes to bounded temporary stdout and stderr files in a private directory. For sources
with `ask_labels`, the captured response includes the signed-in viewer login, assignee logins and
labels. The separate `blocked_labels` response carries issue coordinates and label names. The files
are removed when capture finishes, including on handled errors. Complete measurements are fresh for
30 seconds. A Plan fetch in the last 15 seconds of that time queues
the next read while the current measurement stays published, so the page can take the new one
before the old one expires. While Work map is open, a source can refresh about every 18 to 20
seconds, roughly twice the earlier rate. Each GitHub read can make several requests that count
against the signed-in account's API allowance. After a failed early read, Work map keeps the
measurement until it expires and then shows the failure. A later fetch can retry 30 seconds
after the failure. The last failure reason remains visible through the retry, with the
source unmeasured. Expired measurements may remain in memory until evicted on
a later observation or settings invalidation. Compass sends no tracker result to the session
summary or a model. The browser withdraws a retained measurement once its freshness time runs
out or a fetch fails. Tracker asks use the earliest expiry among the sources that declare
`ask_labels`. Local file rows stay available when tracker rows are withdrawn.

<a name="plan-reads-from-a-workspace-tracker"></a>

### Plan reads from Linear

Compass uses the installed `linear` CLI. A declaration selects a workspace and a project,
with an optional project milestone. The CLI contacts Linear with the credential it stored
for that workspace. Compass strips inherited account overrides, masks the global API key in the
CLI configuration, disables dotenv loading and puts an empty config file in the private working
directory to prevent discovery of ancestor configuration. A missing workspace credential refuses the
read. The project and issue URLs must name the declared workspace.

The CLI reads the project, resolves the optional milestone and queries the issues across all teams
within that selection. Titles, workflow states and available dates feed the same bounded capture,
redaction and freshness rules used for GitHub. Compass asks for up to 201 issue rows to detect the
200-item cap. The extra row must be a distinct issue in the requested project and, when selected, milestone. After validating it, Compass retains the first 200 rows and
leaves tracker asks unmeasured. The CLI applies its normal archive filter. For a whole project with milestone issues,
Compass reads the milestone list for step names and manual order. A failed milestone list or
unverified placement leaves the flat goal readable. One fixed API query in the declared workspace
asks the verified project for up to 50 milestone IDs, parent IDs and descriptions. Compass leaves
step completion text empty for unavailable or malformed descriptions. An incomplete page leaves
all completion text empty while keeping the verified steps.

The issue response includes assignee information, labels and blocking relations. Compass reads
blockers from those relations using the existing issue query. Linear's CLI returns up to 100
relations per issue without a completeness flag. Compass withholds blockers when the list reaches
that limit or includes a relation type it does not recognise. A declaration with `ask_labels` adds one read-only API query per complete issue read, scoped to the same workspace and run with
the same credential isolation and capture bounds. The query requests the signed-in account ID
only. Compass uses the assignee ID, label names and issue workflow type to compare issues
locally. It keeps the viewer comparison key, label names and whether each issue is open and
assigned to that account in the in-memory result. Temporary CLI output also contains the
assignee details and label metadata that the CLI returns by default. Publication drops account
IDs and assignee details. A matching configured label can appear in an item reason. A configured
`blocked_labels` rule reads the existing labels and abstains at the 50-entry cap. A published Linear
link is rebuilt from the declared workspace and either the issue key or the project's short ID under the
[host rule](#tracker-links). The URL Linear returns carries the issue or project name in its
path and is never echoed.

After membership is available for publication, an enabled source uses a fixed `linear api` query
in the same workspace to request the IDs, update times and descriptions of up to 20 member issues
at a time. Linear uses the same separate follow-up budget and revision-bound, memory-only
retention as GitHub.

Remove a declaration or start with `--no-plan-trackers` or `--no-plan` to stop tracker reads.
`--no-git` controls local Git reads independently. The CI-read switch controls Check progress.

### Published plan fields

`GET /api/plan` reads the plan on demand and serves the JSON with `Cache-Control: no-store`.
Only a direct loopback peer with a loopback Host can read it. Forwarding headers, a trusted
login proxy, an `--allow-host` name or a wider `--host` bind grant no access. Browser
navigations and cross-origin fetches are refused. An admitted request gets 404 under
`--no-plan`. A missing settings file returns only `state: not-configured`, which the page answers with a setup
prompt rather than a plan. On native Windows the same request returns the platform refusal, never
`not-configured`. Refused settings
return `state: refused` and a closed `reason`.

A tracker goal publishes its configured `done_when` as `doneWhen` through the same published-text
filter as its title. The filter strips unsafe control and formatting characters while preserving
ordinary line breaks, tabs, script and emoji joiners, and complete subdivision flags. It then
redacts credentials, reduces URLs to hostnames and caps the text.
The sentence appears whether or not a validated tracker link is shown, including when a privacy
marker withholds the link. If several current reads publish the same goal, the earliest entry
with a sentence supplies it and the newest read supplies membership.

Each goal's `steps` list has `n` (step number), `name`, `doneWhen` (text or null) and
`items` (published lane IDs). The same filter redacts credentials, reduces URLs to hostnames
and caps the step name and Done when text. A missing item row, incomplete or conflicting
membership, or an invalid step list yields `steps: []` and leaves the goal and its available
items in the flat list. Steps can carry names and completion text from the goals file, from
project milestones, or from GitHub direct sub-issues with children. A tracker step uses a
`Done when` line or the first sentence of its description or issue body. Compass masks links
and credentials in the complete text before choosing that line or sentence. It leaves the
condition empty when it cannot safely publish the excerpt as a single line. See the
[Work map contract](../design-work-map.md#published-plan) for membership and order.

For tracker items, `waitsOn` is an optional list of published item IDs and plain outside references
(GitHub `owner/repo#number` or a Linear key). Outside GitHub references require verified public
repository visibility. Compass publishes no outside blocker URL. The list holds up to 20 entries
and `waitsOnOmitted` gives the count beyond that cap when positive. An empty list means the read
found no blockers. Incomplete reads, contradictory identities and withheld references leave both
fields absent. The browser can derive Unblocks from
these rows. Compass makes no reverse dependency read.

A tracker item can publish `summary`, the first prose paragraph of the issue body or description,
up to 280 characters, and `checklist`, up to 20 lines of 200 characters each. Each checklist entry
has `text` and `checked`. Compass redacts credentials, reduces links to hostnames and removes
control characters, Unicode direction overrides and isolates from both fields. An ellipsis marks
shortened text. If a checklist exceeds 20 lines, the summary slot reports the limit and the
checklist is omitted. An unread body omits both fields. A body with no checklist omits `checklist`.
Compass reads the text after the item list, keeps the filtered text in the running board's
memory only, per source and keyed by issue and revision, and writes none of it to disk.
Set `"issue_text": false` on a source to turn off both text fields and their optional reads.
The tracker schemas supply no separate counts for Markdown tasks, so the switch also leaves
the counts unavailable. See the [issue text ruling](../design-work-map.md#ruling-10-issue-text).

A configured reply has `state: ready` and the following fields.

| Field | Published contents |
|---|---|
| `goals` | `id`, `title`, `doneWhen`, `lanes` (stable lane IDs), `steps` (ordered goal steps or an empty list), optional `stepsReason` (`no-steps` for measured absence or `unverified` when placement could not be established), `proposal` (`Proposed, not merged` for draft-only goals, null otherwise), `date` (a tracker due or target date, or null) and `additionalDates` (available tracker update and completion dates). Optional `itemCap` is the positive item limit when the displayed goal comes from a verified prefix of a capped tracker read. |
| `lanes` | `id` (the stable issue ID derived by Compass or the admitted brief slug), `title`, `doneWhen`, `state`, `date` (the tracker update time or the brief's date, when available), `additionalDates` (available tracker due and completion dates), `sessions` (board session keys, objects with `key` and `linkedBy`, or null), `sessionsReason` (explains an absent or partial list. See the [session join](#plan-session-join)) and `link` (the lane's tracker issue under the [host rule](#tracker-links), or null for a lane from a file or brief, or one without a validated address), plus optional `waitsOn` and `waitsOnOmitted`, `summary` and `checklist` as described above, and optional `reason`. A reason for a blocked, waiting or dropped item can name the mapped status, a matching configured label, the session harness, a mapped file state or a known close reason. It includes no tracker title, body, comment, session text or elapsed time. `linkedBy` names the matched branch, plan file folder name, or `lane_folders` entry and folder name. Compass omits explanations carrying private absolute paths and applies the usual credential redaction, URL host masking and 512-character cap to the remaining text. `state` follows the [item state rules](../design-work-map.md#item-states-and-precedence). |
| `asks` | `id`, `text`, `at` (the log time or null), `timeLabel` (`from the log` when timestamped, otherwise null), `source` and `lane` (its `id` and `title`, or null). |
| `trackerAsksEnabled` | Whether any tracker source declares `ask_labels`. |
| `trackerAsks` | Null when no source declares `ask_labels`, any such source lacks a complete ask read, signed-in accounts differ or come from different providers, or issue observations conflict about whether an ask or review rule matches. Otherwise one row per matching open issue, with `title`, `linkHost` (the tracker web hostname), `source` (the source label), `kind` (`review` when a matching label is in `review_labels`, otherwise `decision`), `itemId` (present only when the item is published), `lane` (the same ID or an empty string), `goals` (published goal IDs) and `link` (a validated issue address under the [host rule](#tracker-links), or null when none is available, in which case the page links `linkHost`). An empty list means a complete read found no matches. |
| `trackerAsksFreshForMs` | Null when tracker asks are unmeasured. Otherwise the remaining lifetime in milliseconds of the earliest-expiring source with `ask_labels`, including when the measured list is empty. |
| `design` | `title`, `summary` (always null), `decided`, `source` and `date`. |
| `tracker`, `inventory` | `title`, `group` (including the closed fallback `Status not recognised`), `source` and `date`. |
| `diagrams` | `title`, `caption`, `kind`, `source`, `date`, `linkHosts` and `body`. |
| `sources` | `label`, `kind`, `fileLabel` (the file's label from the settings, or null), `position` (the source's place among files of its kind in the repository or tracker declarations of its kind, or null when it is the only one), `state` and a closed `reason`. Tracker states are `ok`, `empty`, `refused`, `refreshing`, `retrying` and `expired`. A `retrying` source carries its last failure reason. Tracker reasons are `disabled`, `refreshing`, `expired`, `cli-missing`, `signed-out`, `rate-limited`, `timeout`, `not-found-or-inaccessible`, `partial-result`, `unreadable-output`, `limit-exceeded`, `cli-failed`, `missing-team-scope` and `unknown-workspace`, or null after a complete read or a verified capped prefix. Optional `itemCap` is the positive limit on a retained, capped tracker read. File sources include draft comparisons and refused lane folders. `link` identifies the page a retained tracker read came from, under the [host rule](#tracker-links), and null for every file, folder and brief source. Path-shaped repository labels are replaced with a numbered repository name. Path-shaped file labels are omitted. No field carries a local path. |
| `trackerRead` | Null when no fresh tracker result is included. Otherwise `freshForMs` is the remaining lifetime of the earliest-expiring result. `localGoals`, `localLanes` and `localSources` hold the rows for when all tracker reads expire, using the same fields as `goals`, `lanes` and `sources`. Each entry in `updates` carries `freshForMs` for the next deadline, the resulting `sources` rows, and `goals` and `lanes` changes. Each set of changes contains `remove` (row IDs) and `upsert` (replacement or new rows using the same goal or lane fields). |
| `unreadSessionStores` | The closed harness keys for stores Compass couldn't read in the board snapshot used for session matching. The list carries no paths, error strings or session identifiers. |
| `logRejected` | The count of rejected log lines, or null if the log could not be read. |
| `limits` | Compass cannot detect health information or confidential text typed into these sources. |

<a name="tracker-links"></a>

A tracker `link`, on a source, a lane or a tracker ask, is an `https` address on `github.com` or
on Linear's own web domain, and nothing else. Compass rebuilds it from parts it has already
validated: the declared GitHub repository, owner and number, the issue number and repository
from the issue's own checked URL, whether a project's checked URL was an organisation's or a
user's, and for Linear the declared workspace with the issue key (checked against the issue's URL) or the project's short ID (checked against the project's URL). It never
copies a URL from tracker output, and a Linear link never carries the name-bearing part of
Linear's own URL. A Linear milestone has no page of its own, so its source links to its project.
Every path part must be letters, digits, `.`, `_` or `-`. A link is dropped, and its row kept
without one, when credential redaction would change it or when a plan privacy marker matches its
owner, repository, `owner/repository` or workspace. A GitHub repository's `owner/repository` is
one more name a marker is checked against, so a marker without `/` drops exactly the links it
dropped before, and a `token` or `substring` marker such as `org/atlas` also drops
`my-org/atlas`. The page checks each link again before rendering it: an address
that is not `https`, names another host, or carries a user, password, port, query or fragment
renders as plain text. Opening a link is the reader's own visit to the tracker.

Linear reads can be refused for these reasons.

- `unknown-workspace` shows “Sign in to the declared workspace with your tracker CLI.”
- `missing-team-scope` shows “Set a default team in your tracker CLI.”

A date contains `label` and `at`. A missing primary date is null. The additional dates list
includes only dates the tracker supplied. Compass applies its credential
redaction to source text and replaces link candidates with their host before capping text. The
`link` fields are not source text: they are rebuilt under the [host rule](#tracker-links), never
copied from it. It masks
the rest of each link token through the next whitespace, including tails attached to Markdown links,
and drops destinations with no usable host. A host with a non-ASCII letter or combining mark, or
with an ideographic, full-width or half-width full stop between labels, is masked unnamed, and so is
one followed by a backslash, a full-width solidus, or an invisible character such as a zero-width
space before its path, because a browser and Python's URL parser read those hosts differently. A
trailing dot after a host is left out of its name. A host with one of those stops or a non-ASCII
top-level label counts as a link only before a path or a port, and its mask ends at the next
ideographic punctuation mark, so CJK prose that contains a full stop stays readable. A CJK top-level
label before a full-width solidus is read as prose. A bracketed IPv6 address before a port, path,
query or fragment counts as a link, and one with a zone after `%` is masked unnamed. An IPv6
address, a host before a full-width solidus or an invisible character, and a git remote whose path
holds a colon are masked with their whole token, back to the whitespace, quote or bracket before it,
so the mask covers any userinfo another link in that token would mask. When another link form starts
inside one of them, the mask runs to the end of the line, as that form's own mask can after an
unmatched quote. A host glued to a word, digit or hyphen before it counts as a link too, and so does
a `data:` URI glued to text. A `webcal:` or `web+name:` link is masked unnamed. A plain git remote
such as `git@host:org/repo.git` shows only its host. One whose path holds a colon, starts with a
slash or holds an `@`, whose host is an opaque scheme's name, or that is a Markdown link's
destination shows no host, since what follows the colon may be another link or a password. When an
`@` comes before the first slash of a path that holds a colon, the text before it is read as
userinfo of the remote after it. Userinfo before any of these hosts or before a `www.` host, such as
`user:password@`, is masked with the link back to the whitespace, quote or bracket before it,
because a password can hold `/`, `?`, `#` and `@`. Some prose stays masked because the same text is
a link elsewhere: a name ending in `.md`, a country's top-level domain, before a backslash; a word
glued to a dotted quad, such as `v1.2.3.4/x`; `image@sha256:` or `pkg@1.2.3:` before a path, which
git reads as remotes; and a CJK label after a full stop before `/`. When a link with a scheme, a
`www.` host or a dotted host before a path starts later in the same token, these forms mask only up
to it, its userinfo included, and name a host only if it ends before that and no backslash sits in
that userinfo. That link keeps its own mask and host, so these forms never show text the other forms
hide. The link scan's time grows linearly with the text. Each
source is capped, a repository file at 256 KB, a brief at 64 KB and the log at 1 MB, and the
slowest inputs found took under a second at 250 KB and under four seconds at 1 MB, where the
previous scan took 90 seconds or more at 250 KB. The lane ID rule applies to brief
slugs, log lane references, tracker lane cells, lane-folder settings keys and published lane
references. Each ID must
fit the slug grammar and pass through credential redaction unchanged. The cap keeps redaction
markers intact. It is 512 characters per text field and
8,192 for a diagram body, with up to 32 distinct hosts per diagram. The JSON excludes source
paths, refs, commit IDs, line numbers and raw status words that the grammar did not recognise.

<a name="plan-session-join"></a>

The session join uses working folders, when recorded, and whether each board row recorded its
session's end or a wait on the reader. Compass keeps this evidence in memory and uses the newest
published board snapshot, including the All sessions view when it published last. The snapshot
must still pass the board's freshness and validation checks to supply a session wait. Compass
reads only session keys
from the older snapshot to detect omissions. If the newest snapshot omits a session from the
older one, records a collector failure or finds a session store it cannot read, Compass publishes
`cannot-match` alongside any confirmed matches from the newest folders. This includes a store that
disappears after discovery, a Goose or OpenCode database that is no longer the file discovered
(never opened) or whose open cannot be shown to hold that file (the descriptor SQLite opened
is compared with the one checked, and where the platform lists no descriptors, as on Windows,
the open is reported unreadable), a database path with a different identity at the post-open
check, a worker store or session transcript that cannot be scanned, and an
existing Goose, OpenCode or Cursor database when Python lacks SQLite support. A store absent at
discovery or a readable empty store leaves coverage complete. Compass reads the OpenCode schemas
listed in [Compatibility](../../COMPATIBILITY.md#opencode-session-stores).

The default view also leaves coverage incomplete when its time window excludes a session without
an observed end. For Antigravity and Cursor, Compass checks an old worker's parent before
counting an omission. A parent already present in the view or with a confirmed end settles
the worker's coverage. An unreadable link or a parent whose activity cannot be established
leaves coverage incomplete. With `--no-events` or when a harness records no end, an old session
can still be running as far as Compass can tell. The store read failure and age omission flags
stay in the snapshot's private metadata.

Compass checks each session folder's ancestry under the declared privacy rules before comparing the
device and inode to the declared lane folders. It links a session when exactly one lane folder
appears in the admitted ancestry, and links it to no lane when two do. A session below no lane
folder, whose board row has not recorded its end, may join a tracker lane by its checkout's
branch: for those folders only, after the ancestry check admits them, Compass reads the
checkout's `HEAD` and, unless that file is detached, the repository's `config` and the worktree's
own config, for where Git keeps the refs, the `origin` URL and any `insteadOf` rewrite. For a
detached `HEAD` file it reads nothing more of the repository, config included, except that it looks
for an entry named `reftable` in the checkout's Git directory without opening it, since Git ignores
the `HEAD` file of a reftable repository; finding one leaves the branch unread. For a
repository whose config sets `extensions.refStorage` to `reftable`, it reads the branch from the
`reftable/tables.list` in the checkout's own Git directory and the tables it names instead of
`HEAD`. For a checkout on a branch it also reads that branch's own ref, to learn whether it is a
symbolic ref, and follows the chain as Git does (at most four branches, the limit Git's five
levels leave after `HEAD`) to the branch at its end: in a `files` repository, the branch's loose
ref file, if any, under `refs/heads` in the common Git directory (a linked worktree's main
repository; no symbolic ref lives in `packed-refs`), and in a reftable one, the common Git
directory's tables as well as the worktree's own. For a branch with no loose ref file, it also
reads the common directory's `packed-refs`, only to check that Git could read it: Git stops on
one it cannot, even for a branch it does not hold. These are the same guarded reads, with the
same 256-byte cap on a loose ref file, an 8 MB cap on `packed-refs` and the same table caps, and
no other ref files are opened. Tables
read for one board refresh are kept in memory for the rest of that refresh only, so the checkouts
of one repository share them. It reads `HEAD` and the config for every such checkout, whichever
tracker the lanes come from and whether or not a source lists `branch_repos`. Both
reads use the guarded plan file primitives: held directories, the privacy rules on every folder
walked, including the Git directory a linked worktree points to, no symbolic or hard links, and a
byte cap (256 bytes for `HEAD`, 256 KB for a config, 8 MB for `packed-refs`, 16 KB for
`tables.list`, 4 MB for one table and 8 MB for a stack of at most 64 tables). A table name must
be a plain name inside the `reftable` folder. Compass climbs from the session folder to the
nearest folder with a `.git` entry or a bare layout (`HEAD`, `objects` and `refs` at its root).
Before using a discovered bare layout, Compass reads `safe.bareRepository` once per Work map
reply. It checks the system file first, unless `GIT_CONFIG_NOSYSTEM` disables it. The path comes
from `GIT_CONFIG_SYSTEM` or from a verified installation layout of the Git executable on PATH.
Apple Git can load a toolchain config even with a system override, so an unverified macOS
installation leaves the system scope uncertain. Next Compass checks `GIT_CONFIG_GLOBAL` if set.
Otherwise it checks `$XDG_CONFIG_HOME/git/config`, with `$HOME/.config` as the XDG default,
followed by `$HOME/.gitconfig` when `HOME` is set. With `HOME` absent, only an explicitly supplied
XDG home can provide a default global path. Command settings inherited through
`GIT_CONFIG_COUNT` and `GIT_CONFIG_PARAMETERS` come last.

The repository config has no say in this setting. Compass holds and checks each protected
config directory against the privacy rules before looking up anything beneath it. It allows
verified platform directory aliases and reads up to 256 KB from each regular, single-link file.
Other links, relative or ambiguous paths, unreadable files, invalid settings and unresolved
includes leave the policy unknown. An unknown system location leaves the policy unknown unless
a later scope supplies a valid setting. Compass keeps only the decision for the reply. If the
setting is `explicit` or the policy is unknown, it leaves the checkout unknown before opening
the bare repository's `HEAD` or origin config.
Compass resolves any `.git` file and `commondir` pointer, then checks that the common Git directory
has searchable `objects` and `refs` directories that pass the privacy rules and are free of symbolic
links. If a bare repository points to a separate common directory, both layouts must pass.
Compass treats the checkout as unknown if a layout check fails, a discovery marker disappears
during the read, or bare and `.git` layouts overlap. For a session
inside a linked worktree's Git metadata directory, Compass leaves the branch unknown. Each
parent in the climb must be one the privacy walk admitted, so a folder moved after the walk
cannot lead into a private one. It runs no program, and `--no-git` stops these reads. The branch must be
`refs/heads/<name>`. A detached `HEAD` is no evidence. A `HEAD` naming a branch Git would refuse,
or a ref outside `refs/heads`, leaves the branch unread.
So does a branch that is a symbolic ref to a ref outside `refs/heads` or to a name Git would
refuse, a chain that loops or runs past the limit, and a loose ref file that is neither an object
name of the repository's length nor a symbolic ref, or cannot be read. Reasons include a symbolic
or hard link, an oversized file, a special file, a file where a folder should be, or a folder that
the privacy rules refuse, including one with more than 4,096 entries when marker files are set.
A directory at the exact ref path goes through the same guarded directory walk. If admitted, it
counts as an absent loose ref, as it does in Git. An absent loose ref names the branch only when
`packed-refs` is absent, or is a regular file under its cap holding only the lines Git writes
there, with object names of the repository's length. A `packed-refs` that is a folder, a link,
over its cap or holds any other line leaves the branch unread: Git stops on a file it cannot read
or parse, and Compass reads no file past its cap. So does any `packed-refs` when the config is
over its cap, because Compass then cannot tell that length. A repository with no config is SHA-1,
as Git takes it.
So does a repository whose `config` sets `extensions.compatObjectFormat`, in either ref storage,
because some builds of Git refuse it, and one whose `config` Git's grammar rejects. So does a
repository whose `config` Git would refuse for its format, in either ref storage: a format version
above 1, any `extensions` value Git refuses (even with a valid one on a later line), with version 1
an extension Git does not know, or with version 0 one only version 1 allows. So does a reftable
stack Compass cannot place: a table over a cap, linked or damaged (any table in the stack, as Git
reads them all), a table of another hash than the repository's `extensions.objectFormat`, a table
still missing after Compass reads the list once more (Git compacts a stack by deleting the tables it
replaced, so Compass reads the list again once, where Git keeps trying for a few seconds while the
list changes; a list or table replaced during the read is read again the same way), a deleted
`HEAD`, tables out of update-index order, a stack that would take more parsing than a fixed bound
(16 MB of names built, each record counted as at least 128 bytes), or a ref storage value Git would
refuse or that keeps the refs elsewhere. In each of these cases the
origin is still read, and it limits which lanes that checkout makes Compass unsure about. A `HEAD` that is neither a ref nor a commit,
or no `HEAD`, makes the checkout unreadable, because Git would then use the checkout above it.
From the remote, only its host and repository are kept, and only when the config names exactly
one plain URL for the remote named exactly `origin`, includes no other file, and no `insteadOf`
rewrite in that config or the worktree's own config covers the URL. Values are read as Git joins
them, so a continued `url` or `insteadOf` is one value and a continued line that begins with `[` is
never a header. Whitespace is read as Git reads it: a vertical tab or form feed is no whitespace,
so a config line that starts with one is a file Git rejects, and one at the edge of a value is part
of the value. A NUL byte is accepted in a comment or a value, as Git accepts it. A config that
names no `origin` remote means the checkout has none, unless the repository's common Git
directory holds a `remotes/origin` or `branches/origin` entry, which Git still reads as a remote
and Compass only looks for, never reads. Those two folders are held like every other folder the
read walks, so a `remotes` or `branches` entry that is a link, a file, a folder the privacy rules
refuse or one that cannot be read leaves the origin unknown. Git refuses to load a config with an
invalid remote, for every remote and not only `origin`, so the origin is unknown when any remote
has a `fetch` or `push` refspec Git would reject (checked against Git's refspec and refname rules,
and stricter than Git: a quoted refspec or one with a trailing comment counts as unclear, including
the quoted form Git writes for a branch or remote name with `#`, `;` or `"`), a
boolean key such as `mirror`, `prune` or `promisor` with a value Git does not read as a boolean,
or a key written without `=`. Compass is stricter than Git about booleans too: Git also takes any
integer, and Compass counts every integer spelled other than a plain `0` or `1` as unclear. A URL that is not valid UTF-8, or
has a space or a control or other non-printing character, leaves the origin unknown rather than
naming a repository Git never fetches from. Compass does not check the rest of what Git refuses,
so the origin is still named when the only fault is a bad remote in the user's global or system
Git config, or a value outside `[remote]` that Git refuses, such as a
`core.bare` that is not a boolean, a `branch.main.remote` with no value or a `fetch.prune` that is
not a boolean. Any other
config, including one with an include Git follows (`[include]` and `[includeIf "..."]`, not a dotted `[include.path]`, which
Git does not follow), a rewrite or section header Compass cannot parse, an `origin` it cannot
read, a URL with a NUL byte or a vertical tab or form feed at its edge, or a file Git's grammar
rejects, leaves the origin unknown, and so does an `origin` on a host other than github.com, such
as an SSH host alias. A rewrite in the user's global or system Git config is not read. The plan
source refusal reads the same grammar more widely: it still declines on a NUL byte, a lone carriage
return inside a header and every dotted include spelling, because there declining on doubt is the
intent. A branch that names exactly one lane's issue links the session to that lane; one that names
none or two links nowhere. A session no folder or branch links joins a lane when its first or
latest prompt, as its board row holds it, names exactly that lane's issue by its web address
(`https://github.com/owner/repo/issues/N`, or a Linear issue address in the source's workspace)
or as `owner/repo#N`. On Claude Code the first prompt may be a message another local session
sent this one (`first_prompt_sender`, see [Local history](local-state.md#local-history-the-session-history-store)), so a session a peer asked to work on an issue joins
it the same way. This applies to ended sessions too, including one whose folder was not
recorded or cannot be looked up. A row keeps 140 characters of a prompt, so a link that ends a
prompt that long is ignored: its number may have been cut short. Two such issues in the plan, or one
that differs from the branch's, link nowhere and leave both lanes with `cannot-match`. The
prompts stay in memory. A prompt join publishes only `Its first prompt names this issue.` or
`Its latest prompt names this issue.` in `linkedBy`. A running Claude Code session no folder
links also joins the lane the branch of an edited file's checkout names, under the same rules
as its own folder's checkout: the folders of files it or its recently active subagents wrote,
read from the `file_path` of their write and edit calls (see
[the input allowlist](local-state.md#irreversible-actions-hook-side-destructive-shape-matching)), at most
four per session, newest edit first. A call whose result is marked as an error, which is how a
refused edit is recorded, is not counted. They stay in memory. Such a join publishes `It edited
files on branch <branch>, which names this issue.` in `linkedBy`, unless the branch looks like a
path. An edited checkout only adds a session to its lane: the edits read are a sample, so they
never let another lane say none was found. A session whose end the board recorded joins by folder
or prompt, never by branch, because a shared checkout's current branch says nothing about what an ended session worked on. Several live
sessions in one checkout share its current branch, so each joins the lane that branch names. A
Linear key counts as a separate word in the branch, in any case: `orc-3-fix` names ORC-3 and
`orc-3x` names nothing. A Linear source may list `branch_repos`, `owner/repo` names (one to 32,
compared without regard to case). The key then names its lane only in a checkout whose origin is
one of those repositories on github.com, and a checkout whose origin Compass cannot place makes the
lane unsure instead. The list comes from the settings file, stays in the process and appears in no
reply, diagnosis or log. A GitHub number counts when it opens a path segment
(`1180-x`, `name/1180-x`), follows `issue`, `issues` or `gh`, or is written `#1180`, and only
in a checkout whose origin is that issue's repository on github.com. Dates and versions such as
`2026-12-01`, `1.2` and `2.x` name no issue, and nor does a number, `#` number or Linear key
followed by `.`, such as `py-3.12` or `#2.x`, unless a word of letters other than a lone `x`
follows the `.`: `1180.fix-typo` and `orc-3.wip` still name their issues. A successful join can
publish the matched branch or declared folder's final name in `linkedBy`. Compass keeps the remote
in memory. The session's working directory stays private. `sessions` is a list of references when
any session matched. Otherwise it is `[]` with
`sessionsReason` `none-found` when Compass could have matched the lane and no unresolved session
could belong to it. The evidence comes from an admitted lane folder or a checkout with a branch
that could have named its issue (for GitHub, a checkout of that issue's repository) and names
some issue. A branch that names none, such as `main`, is no evidence, since a session there may
drive any lane's work from another checkout. With no
matched sessions, the list is null with `cannot-match` when the lane has neither source of
evidence; when its declared lane folder was refused; when a session sat in two lane folders, or
on a branch naming two lanes' issues, one of them this lane's;
when a session checkout that might name it could not be read; when a session checkout's branch
could not be read and its origin allows the lane (Linear lanes whose repository rules allow
that checkout, and GitHub lanes of that origin's repository or every GitHub lane when the
origin is unknown or not on github.com);
when a session checkout's origin is unknown or not on github.com and its branch names the
lane's GitHub number, or names this lane beside such a number; when a session folder that could
be in the lane could not be looked up; when the lane's tracker sources name different issues for
it, or one names an issue and another none; or under `--no-git` when a tracker lane has no
usable folder or a running session outside the lane folders might be on its branch.
When Compass cannot place a session that could belong to the lane, the lane keeps any known
matches and carries `cannot-match`. This includes a running session without a recorded folder
and the cases above where the session's folder, checkout, branch or origin leaves multiple
possibilities. Other lists of matched keys carry a null reason. The list is null with
`not-checked` only for a cold snapshot. A private or deleted session folder joins no lane and
its checkout is never read. A privacy marker that matches a component of the recorded path
excludes the session before filesystem lookup, even when a parent denies access. After a
permission denial, Compass checks names of reachable target folders and the remaining names in
readable link text where lookup stops. This check follows up to 40 links. A matching name
excludes the session. If the link text is unreadable or the check needs a forty-first link before
it finds a match, the folder remains unexamined and affected lanes publish `cannot-match`.
The same exclusion applies when Compass can look up a folder's ancestry but cannot clear it under the
ownership rule or the marker scan cap. Folders above the user's own,
such as `/` or `/tmp`,
are checked under the privacy rules without the ownership rule; lane folders keep it, so they
never match one. If any session folder's path cannot be looked up, and no private folder on
that path explains it, every lane that session could be in publishes `cannot-match`, with any known
matches. A running session can affect any lane it could match. An ended session can affect only
lanes with a folder, and only when it has a recorded folder itself. A folder lookup that
refuses at every refresh still gives `cannot-match`.
That covers a folder the system refuses to open or list, and any error other than a missing
folder, a file in place of a folder or a link.

Plan text and its source diagnostics stay out of the board's session rows, event stream and
[local history](local-state.md#local-history-the-session-history-store). Fetching the plan does not collect
session rows. Tracker CLIs use [temporary capture files](#plan-reads-from-github). Compass keeps
the [saved lane states](#saved-lane-states-for-the-session-summary) when the session summary and Git
reads are both on. It also keeps [screened tracker status names](#plan-settings-and-source-admission)
from complete tracker reads for diagnosis. `--forget` clears both.

### Saved lane states for the session summary

The SessionStart hook starts no program. It uses saved file-based lane states and leaves out CLI tracker results.
The board saves what it published instead.

| File | What it holds | Who writes and reads it | Age limit | Off switches |
|---|---|---|---|---|
| `compass-plan-states.json` in the Compass home | The time it was written, the SHA-256 of the `compass-plan.json` bytes it was built under, each file-based lane ID with its published `state` from the closed list above, and the lane IDs that serve each file-based goal on the main branch. No plan text, goal IDs, titles, dates, paths, session keys or draft goals. Owner-only (`0600`), at most 256 KiB. | `GET /api/plan` rewrites the whole file through a temporary file and a rename each time it builds a ready plan while `summary.enabled` is on and Git reads are on. With `summary.enabled` on, a board run with `--no-git` leaves the last file in place because it skips the local Git reads. A board that reads the settings with `summary.enabled` off deletes the file. A failed write leaves the earlier file to age out. The SessionStart hook and `--plan-slice` read it through the guarded state read, which refuses a symbolic link, a hard link or a file that is not an owned regular file, and reject duplicate keys, unknown fields, values of the wrong type, lane IDs outside the lane ID rule and states outside the closed list. They use it only while the settings file has the digest it names and while every declared local tracker and goals file is still admitted (by the board's metadata checks, with no Git): changed settings, or a repository that has gone or become private, read "not measured" until the board reads the plan again. It is never published. | 24 hours from the time it records. A file older than that, or dated more than 60 seconds ahead of the clock, reads as missing, and state and progress say "not measured". | Turning `summary.enabled` off stops new writes, and the next board read deletes the file. `--no-plan` writes nothing and removes nothing. `--forget` deletes the file. |
