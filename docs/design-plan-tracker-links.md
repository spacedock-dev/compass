# Plan tracker links and the branch join

The Plan page links each tracker source, tracker lane and tracker ask to the page Compass read.
A session outside all admitted lane folders can join a tracker lane by its checkout's branch.
[Tracker links](security/work-map.md#tracker-links) and the
[session join](security/work-map.md#plan-session-join) in SECURITY.md own the contract;
[the module map](design-runtime-architecture.md) says which files implement it. This record keeps
the owner rulings and the alternatives that were weighed and rejected.

## Owner rulings, 2026-12-01

- A tracker address is published only as `https` on the provider's own host, rebuilt from the
  validated selector or identifier rather than echoed from tracker text. A source or lane without
  such an address stays unlinked.
- Compass may read a session checkout's `HEAD` and, for GitHub, its `origin` URL, through the
  guarded plan file reads and only for folders that are not private. The branch and remote are
  never published or sent. A GitHub number counts only in a checkout of that issue's repository.
- A plan privacy marker that matches a link's owner, repository or workspace drops the link and
  keeps the row.
- A Linear project milestone has no page of its own, so its source links to its project, with a
  name that says so.
- Folder first: exactly one lane folder wins; two link no lane and the branch is not consulted.
  Otherwise a branch naming exactly one lane links it. A lane with no session says which absence
  applies: Compass checked and found none, Compass can't tell, or not checked yet.

## Decision, 2026-12-03

- A tracker ask opens its issue, at the address its lane row publishes, built from the merged
  lane so the two cannot name different issues.
- An ask without a validated address, including one under a privacy marker, keeps its link to the
  tracker's home page rather than becoming plain text. The issue that asked for ask links accepted
  either; the home page link was kept because it is what the page did before, so nothing a reader
  could open goes away.

## Owner ruling, 2026-12-07

A coordinating session sat on `main` in the item's repository and drove the work from issue
worktrees through subagents. Its branch named no issue, so it joined nothing, and its item said
Compass could not tell which sessions worked on it. The owner chose two more join signals and
corrected one absence rule:

- **A typed issue link joins.** A session that no folder or branch placed joins an item when the
  person's first or latest prompt, as the board row holds it, names exactly that one item's
  issue by its web address or as `owner/repo#number`. It joins ended sessions too, because what
  the person typed stays true after the session ends. A prompt naming two items' issues, or one
  that disagrees with the branch, joins neither and leaves both unsure. A bare `#2` or `ORC-3`
  is not a link: it could be another repository's issue, a version or a list item.
- **The checkout of an edited file joins.** A running session joins through the branch of the
  checkout that holds a file it or its subagents wrote or edited, read from the harness's
  structured write and edit records. For Claude Code that is the `file_path` or `notebook_path`
  of a `Write`, `Edit`, `MultiEdit` or `NotebookEdit` call in the transcript tail the collector
  already reads, its own and those of subagents active within the rate window. Each edited folder
  is read under the same rules as the session's own folder, at most four per session, newest
  edit first, which bounds the checkout reads each refresh (about 4 ms each, measured cold). A
  call whose result is marked as an error, which is how Claude Code records a refused edit, is
  not counted. An edited checkout joins its lane but is not evidence about any other: the edits
  read are a sample, the transcript's tail and recently active subagents, so a session on `main`
  that edits in one item's worktree leaves the other items unsure rather than none found.
  An ended session does not join this way, for the reason a branch does not join it:
  the checkout may have moved on. Edits in two items' checkouts, or an edit that disagrees with
  the branch or a prompt, join neither and leave both unsure. Other harnesses are not read yet.
- **A branch naming no issue is not evidence of absence.** A checkout on `main` says nothing about
  which issue its session works on, so it no longer lets an item say Compass found no session.
- **Rejected:** the working folders of subagents, because Claude Code records the parent's
  checkout as a subagent's working folder and the subagent reaches a worktree only through its
  shell; and paths in shell commands (`cd`, `git -C`), which are text the session wrote, not a
  record of where it worked.

## Why an empty list needs evidence

An empty `sessions` list would read as "nobody is on this". It is published only when the lane
could have been matched: it has an admitted folder, or some readable checkout had a branch that
could have named its issue and named some issue itself. A GitHub lane counts only checkouts of
its own repository as evidence,
since a branch in another repository can never name it. A checkout that could not be read might
name any tracker lane, so every affected lane keeps its matches and says "can't tell". With Git
reads off, the same uncertainty applies to every admitted live session outside the lane folders.
This is the "structurally-present default" rule in
AGENTS.md applied to a new field.

The same rule covers every session Compass could not place. A lane whose declared folder was
refused might hold a session Compass cannot see. A session inside two lane folders, or on a branch
naming two lanes' issues, might be working on either. Each affected lane says "can't tell" and
keeps any matches it already has. An unread branch or unplaced origin qualifies the list only on
lanes the checkout could still name. A `HEAD` naming a branch Git would refuse, or a reftable stack Compass
cannot place, is a checkout whose branch is unread rather than a checkout on no branch (see
[the 2026-12-03 edge cases](#branch-matching-edge-cases-2026-12-03) and
[reading reftable](#reading-reftable-2026-12-03)).

"None found" is also worded for what it measures. Until 2026-12-07 a session on `main` counted
as checked evidence, and its lane said Compass found no session for it. A coordinating session on
`main` showed that was a confident wrong answer, so a branch must now name some issue before it
counts ([owner ruling, 2026-12-07](#owner-ruling-2026-12-07)). The lane still says Compass found no
session for it, not that nobody is working on it, because a fork or another repository is
invisible to it.

## Continued config values, 2026-12-03

The checkout read split a config on newlines and matched each line, so it did not follow a value
continued with a trailing `\`. That made two mistakes. A continued shell alias whose next line
began with `[` read as a section header Compass could not parse, which took the origin away from a
checkout that used to match. And a continued value whose next line looked like
`[remote "origin"]` could pass for a real origin section.

Compass now reads the config with the grammar its include check already used, shared in
`git_config.py`, so a continued value is joined with its next line as Git joins it before anything
is taken for a header. A continued `url` or `insteadOf` is read whole, and a continuation is no
longer a form Compass refuses to parse. Nothing else relaxed: a file Git's grammar rejects has an
unknown origin and never "no origin", and includes, dotted sections, a key on its header's line,
`insteadOf` values Compass cannot parse and more than one `url` still make the origin unknown. The
alternative of joining continuations with one more pattern was rejected: it would have been a
second reading of the same grammar, which is how the two readers drifted apart.

## Config forms Git reads that the origin read left unknown, 2026-12-03

Review of the continued-value change found cases where the origin read said it could not tell
and Git read the config fine, and two older ones where it named something Git would not fetch
from or called a checkout originless. Each was confirmed with Git 2.56 (`git config -f FILE
--list -z`, `git remote get-url origin`).

Now read as Git reads them:

- A NUL byte in a comment, including one after a header, or in another key's value. Git accepts
  those, and the grammar refused the whole file.
- A lone carriage return, alone or among spaces and tabs, between a header's section and
  subsection.
- Dotted `[include.path]` and `[includeIf.x]`. Git does not follow them: the first is a section
  of its own, and a dotted name cannot hold the `:` every `includeIf` condition needs. The origin
  read now checks the items it already parsed (`git_config.includes_in`, with its dotted
  spellings off), so each config is parsed once. `config_reaches_outside`, which the plan source
  refusal uses, keeps its dotted spellings on and refuses on a NUL byte and a lone carriage
  return in a header, as before. It is more conservative than before only where a vertical tab
  or form feed stands where the grammar allows only whitespace: at a line's start, or after a
  header, alone or among blanks. Git rejects those files too, so it refuses.

Now read as unknown where the origin read used to name one:

- A line that starts with a vertical tab or form feed, which Git rejects. Whitespace here is
  space, tab and carriage return, as in Git. A vertical tab or form feed at a value's edge is now
  part of the value, as Git keeps it, and a URL that holds one is not a plain URL.
- A `remotes/origin` or `branches/origin` entry in the common Git directory, which is where Git
  looks, linked worktrees included. Compass looks for the entry and never opens it. Each folder is
  held first, as the other plan reads hold theirs (`_plan_subdirectory`, with the privacy rules,
  never through a link), and the entry is then looked for with the same held-directory stat. That
  adds one held folder open for each of the two folders that exists. The first version stat'd
  `remotes/origin` as one path, which followed a linked `remotes` folder and looked inside a
  folder the privacy rules never admitted. The origin is unknown even when the config defines
  one as well.

Accepted limits, each left unknown rather than matched:

- A NUL byte inside a `url` or `insteadOf` value. Git cuts the value at the NUL and fetches from
  the part before it. Matching that would be one more rule for a file nobody writes, and unknown
  is the safe answer.
- A NUL byte inside a header's subsection, escaped or not. Git cuts the name at the NUL, so
  `[remote "origin\0x"]` becomes `remote.origin`, and `[remote "origin.url\<NUL>"]` followed by
  `x = URL` reads as `remote.origin.url`. The grammar rejects both, so the origin is unknown. The
  first version refused only an unescaped NUL there, and called such a checkout originless or
  named an origin Git does not fetch from.
- A `url` with a vertical tab or form feed at an edge. Git fetches from that URL, byte included.
- Reading the origin out of a `remotes/origin` or `branches/origin` file. Git's own manual
  nominates them for removal.
- An origin left unknown where Git reads the config's origin or finds none: a legacy file beside a
  config origin, a `remotes/origin` that is a folder or a dangling link, an empty `branches/origin`,
  and a `remotes` or `branches` entry that is a link, a file, a folder the privacy rules refuse or
  one that cannot be read. Each costs a match, never names a wrong repository, and the first is the
  one a real checkout could hit, after a hand-added or renamed remote.
- `[include "x"]` and a bare `[includeIf]`. Git does not follow either, but both are headers a
  person could mean as an include, and a dotted spelling is the only form worth the separate rule.

## Remotes Git refuses and URLs that are not text, 2026-12-03

Two older ways the checkout read named an origin where Git would not fetch from that address,
both found while reviewing the changes above and both reproduced with Git 2.56.

**A remote Git refuses to load.** Git validates every remote it reads, not only the one it was
asked for. An invalid `fetch` or `push` refspec on any remote is fatal, so `git remote get-url
origin` and `git fetch origin` both fail, while the origin read still named the `url` the person
meant. The origin is now unknown when any `[remote "<name>"]` in the config or the worktree
config has:

- a `fetch` or `push` refspec Git's `parse_refspec` would reject. `git_config.refspec_clear`
  follows `refspec.c` and Git's refname rules (`check_refname_format` with a one-level name and a
  pattern star allowed once): a star on both sides or neither, no `..`, no component starting with
  `.` or ending `.lock`, no control or space byte and none of `~^:?[\`, no `@{`, no empty
  component, and no trailing `.` or `/`. An empty `fetch` is valid and an empty `push` is not.
- a `mirror`, `prune`, `pruneTags`, `promisor`, `skipDefaultUpdate` or `skipFetchAll` value Git
  does not read as a boolean. Git dies on the first five while loading the remote, so `git remote
  get-url origin` fails too; it dies on `promisor` only once `git fetch` starts. Measured on Git
  2.56.1 by setting every `remote.<name>.*` key in `git help config` to `maybe` on a second
  remote: these six are the keys whose bad value there stops the fetch.
- a key written with no `=`. Git reports a missing value for `fetch`, `push`, `pushurl`, `proxy`,
  `vcs`, `uploadpack` and others, and Git 2.56 crashes on a bare `tagOpt` or `followRemoteHEAD`.
  The booleans accept a bare key, but a bare key on a remote is not a form anything writes, so
  every one counts.

`test_a_refspec_the_reader_calls_clear_is_one_git_accepts` builds 1,709 distinct values from
every three-part string of twelve refname fragments, plus five hand-picked ones, and checks each
as a `fetch` and as a `push`. Of the 3,418, the check calls 371 clear, and the real `git remote
get-url origin` accepts every one. A one-off run of about 18,000 random values while the check was
written, and a reviewer's run of 5,400 more, found none that Git refused either. The check is
stricter than Git on purpose, and says "not clear" for what it does not unquote (a quote, `#`, `;`
or a backslash in the value), for a negative `push`, which Git 2.56 accepts, and for a negative
`fetch` of 40 or 64 hex digits: Git refuses the length its repository's commit ids have and
accepts the other, and this read does not look up which hash a repository uses. Booleans are
stricter the same way: Git takes any integer (`2`, `-1`, `0x10`), and the check counts every
integer spelled other than a plain `0` or `1` (so `01`, `+1` and `1k` too) as not clear. The
control set is the configs Git writes for ordinary names:
`git clone` with `--single-branch`, `--no-tags`, `--branch` and `--depth`, and `git remote add`
with `-t`, `--mirror=fetch`, `--mirror=push`, `--tags` and `--no-tags`, `set-branches` with and
without `--add`, `rename`, `set-url --push`, a second remote with a dotted or non-ASCII name and
the boolean keys. None turns unknown. Git does quote a refspec it writes for a branch or remote
whose name holds `#`, `;` or `"`, such as `git clone --single-branch -b 'fix#12'`, and that
checkout's origin is unknown. This limit is accepted: it fails safe, such names are rare, and
unquoting would add a second grammar to a check whose job is to agree with Git. Mirroring the refname rules exactly was chosen over a
pattern allow-list because a list narrow enough to be safe would turn unusual remote names
unknown (a name with `@`, a dot or a non-ASCII letter is valid).

The plan source refusal (`config_reaches_outside`) is unchanged: it reads the grammar, not the
remotes, and was already the more conservative reader.

**A URL that is not text.** The URL was decoded as ASCII with replacement, so a URL ending in a
byte from 0x80 to 0xFF named a repository with a replacement character in it. That name matched
no lane, so it was harmless, but it was not what Git fetches from. The decode is now UTF-8 strict
where the URL is read. A URL that does not decode, or that holds a space or a control or other
non-printing character, leaves the origin unknown. That covers U+00A0 and U+0085, and the ASCII
control bytes Git keeps in a value, such as 0x01, 0x1F and 0x7F: a later `strip` would have
trimmed one at either end, though Git fetches from the address with it. A valid non-ASCII name
such as `repo-café` is now named as written. An alternative of cleaning the name in
`git_status.parse_remote` was rejected: by then the evidence of undecodable bytes is gone.

Accepted limits:

- A refspec or boolean written with quotes or a trailing comment, a negative `push`, a negative
  `fetch` of the other hash's length and a boolean written as an integer other than 0 or 1 leave
  the origin unknown, though Git reads them.
- Two kinds of config Git refuses still name the origin, because the read does not check them. A
  bad remote in the person's global or system Git config is one: the read never opens those
  files, as for a global `insteadOf`. A value outside `[remote]` that Git refuses is the other,
  such as `core.bare = maybe`, a `branch.main.remote` or `branch.main.merge` with no value, or
  `fetch.prune = maybe`. Git dies on any bad value it loads, so closing this would mean checking
  every key Git knows.

## Branch matching edge cases, 2026-12-03

A review of the branch join found eight edge cases. Five changed the runtime, one changed the
wording of "Compass found no session for this", and one added a test that the ended mark comes from
the overlay pass. The [Work map settings reference](how-to/18-work-map-settings.md#branch-matching-limits) records
the limits that remain. Most of the runtime changes make Compass claim less: a checkout names
fewer repositories, a marker hides more links, and a folder that keeps refusing says "can't tell".
Three can make a lane say none was found where it did not before:

- An unread branch lets a lane say none was found where it said "can't tell", and only for lanes
  that checkout could never have named: those of another github.com repository, or every GitHub
  lane when the config names no `origin` remote.
- An ended session whose folder refuses its lookup no longer holds tracker lanes without a folder
  at "not checked yet", since it could only ever join by folder. Those lanes can now say none was
  found.
- The dot rule takes a version-shaped branch off a lane it used to join, so `release/2.x` no longer
  joins lane #2, which can then say none was found.

A correction round after review kept "no `origin` remote" apart from "origin unknown". A config
that names no `origin` section says the checkout has none. A rewrite or include that could move it,
a config line Compass cannot parse, or an `origin` on a host other than github.com, such as an SSH
host alias, leaves the origin unknown, and that checkout's branch then makes the GitHub lanes it
spells out say "can't tell" instead of joining nothing.

- A number, `#` number or Linear-shaped key followed by `.` names nothing, so `release/2.x`,
  `py-3.12` and `#2.x` stay off lanes #2 and PY-3, unless a word of letters other than a lone `x`
  follows the `.`. The first rule, any `.`, also took `1180.fix-typo` and `jared/orc-3.wip` off
  issues their sessions were working on, and that confident absence is worse than a missed
  version. A lone `x` stays a version (`2.x`, `node-18.x`), and so does `orc-3.x-port`, because
  `x` there is the version's wildcard. Every form the guide documents still names its issue. A year or category
  prefix (`2024-cleanup`, `deps/3-bump`) still names that number: no shape tells it from
  `1180-links`, and a year rule would blind issues 1970 to 2099 in every repository that large. A
  GitHub number still needs a checkout of that repository and that issue as a lane.
- An `insteadOf` rewrite in the checkout's own config, or its worktree config, that covers the
  `origin` URL means Git fetches from somewhere else, often a fork, so that checkout's origin is
  unknown, as an include already made it. So is a rewrite Compass cannot parse (an inline comment,
  a key on the section line, odd quoting), an include in the worktree config, and
  the dotted section names Git still reads (`[remote.origin]`, `[url.<base>]`), which Compass does
  not parse. A commented-out `insteadOf` line is not a rewrite: Git ignores it, and treating it as
  one would take a match away for no reason. `pushInsteadOf` is ignored: it changes only where a
  push goes, and an HTTPS-fetch, SSH-push setup would otherwise lose its evidence. Applying Git's
  longest-prefix rewrite and parsing the result was weighed and left out: it would keep a
  same-repository HTTPS-to-SSH rewrite matched, but a global rewrite Compass does not read could
  override it unseen.
- A branch that spells out a GitHub number in a checkout whose origin is unknown makes those
  GitHub lanes "can't tell", and so does every lane that branch names beside them, including an
  exact Linear key: the session may be working on either, and joining only the one Compass could
  place would claim it is not working on the other. A branch naming no issue, such as `main`,
  leaves the lanes alone, since it could not have named one in any repository.
- A GitHub address's names gain the joined `owner/repo` beside the owner and the repository. A
  marker without `/` can match the joined name only where it already matches one half: it cannot
  equal a name with `/`, any `/`-free substring of `owner/repo` lies inside one half, and the only
  token the join adds holds the `/`. So existing markers drop exactly what they did, which a test
  checks across all three modes. A special exact-pair rule inside the marker was weighed:
  `component` mode is already that rule, and the special case would put a branch into the folder
  check that no folder name can reach. The `token` and `substring` over-match (`org/atlas` in
  `my-org/atlas`) only hides more, and the guide points to `component` for an exact repository.
- A `HEAD` that is a ref Compass will not read keeps its origin, and makes unsure only the lanes it
  could have named: every Linear lane, and GitHub lanes of its own repository. A checkout with no
  `origin` remote makes no GitHub lane unsure, because the same checkout with a readable branch
  could never name one either. A checkout whose origin is unknown, or on a host other than
  github.com, makes every GitHub lane unsure, because it could be any repository. A `HEAD` that is neither a ref nor a commit, or none at all, still leaves
  the whole checkout unread: Git then passes over that folder to the checkout above, so its config
  says nothing about where the session works.
- A session folder that refuses its lookup used to leave every lane "not checked yet", which, for a
  folder that refuses at every refresh, was never going to change. The owner ruling on 2026-12-03
  was "Partial list in both". When a session folder cannot be looked up or a session could belong
  to two lanes, each affected lane lists the sessions it can match and says "can't tell". An
  ended session can affect only lanes with a folder. "Not checked yet" means a cold snapshot or
  a matched session the board does not list yet.

## Linear keys limited to listed repositories, 2026-12-03

A Linear source may carry `branch_repos`, a list of `owner/repo` names. Without it nothing changes:
a key names its lane in any checkout.

- **The rule.** With the list, a key in a branch names its lane only when the checkout's origin
  is on github.com and is one of the listed repositories, compared without regard to case. A
  checkout with no origin remote, or one in another repository, names nothing for that source,
  and is no evidence either way, so on its own it cannot make the lane say Compass found no
  session. A listed source's lane says that only once a checkout in a listed repository was read.
- **Unknown origins are unsure, as they are for GitHub numbers.** A checkout whose origin
  Compass could not read, or that is not on github.com (an SSH host alias, say), might be one of
  the listed repositories, so a branch there naming the key makes the lane say Compass can't tell,
  never none found and never a match. This is the GitHub rule, reused: one meaning of "Compass
  cannot place this checkout" across both providers.
- **Why a setting.** The key alone cannot say which organisation's repository it was typed in,
  and nothing in the Linear read maps repositories to a workspace. The reader knows, so the reader
  says.
- **Where it lives.** The list is attached to each issue as the read builds it, so two sources of
  one workspace may list different repositories for the same issue. Those copies still name one
  issue, so the lane keeps its link and its branch match, and the repositories are merged: if any
  source lists none, the key names its lane in any repository, and otherwise in any repository
  some source lists. Each source says where that issue's branches may live, so the union keeps
  every one of them. Treating different lists as disagreement was rejected: it dropped the link,
  and a lane with a lane folder then fell back to the folder alone and could say Compass found no
  session while one worked on the issue in a listed repository. Copies that name different issues,
  or where one names an issue and another none, still name none: they link nowhere and match no
  branch, and a lane with a lane folder says Compass can't tell, never none found, because a
  session on that issue's branch outside the folder is invisible to a folder-only lane. A session
  inside the folder is still listed.
- **Strict validation.** A non-list, an empty list, an entry that is not `owner/repo` (the GitHub
  source's repository grammar), a duplicate in any case, or more than 32 refuses the settings
  file with "Tracker N: invalid branch_repos (...)", naming the entry as `ask_labels` does. The refusal
  does not quote the value.
- **Privacy markers.** None needed. The list is read from the settings file, compared with an
  origin Compass already keeps private, and published nowhere, so there is no text for a marker
  to redact. A session folder under a privacy marker is never read, so its origin is never
  compared with the list. The one repository name a reply can carry is the one in a lane's own
  link, as before.
- **Rejected: treating another host as naming nothing.** It would make an SSH-aliased checkout of
  a listed repository say none found while a session works there, the measured-invariant failure
  the GitHub rule exists to avoid.

## Reading reftable, 2026-12-03

Owner ruling, 2026-12-03: build it. Compass reads a reftable checkout's branch itself, without
running Git, under the same read limits and private-folder checks as other checkout reads. Before
this, such a checkout kept its origin and its branch went unread, so every lane it could name said
"can't tell" (the rejected alternative below records that choice).

What changed the answer is the ruling, and where Git is going. Git's own list of planned breaking
changes (`Documentation/BreakingChanges.adoc`, under Git 3.0) makes `reftable` the default ref
storage for new repositories. A limit that covered one opt-in format would then cover most new
checkouts. The same list makes SHA-256 the default object format, so the reader takes version 2
tables and their 32-byte object names too.

How it reads, following Git's format description (`Documentation/technical/reftable.adoc`) and
its source where the description is silent:

- The config decides, as it does for Git: `extensions.refStorage` in the common config, with
  `core.repositoryformatversion` 1. Git never reads a reftable repository's `HEAD` file for the
  branch, so a decoy name there is ignored. A value Git would refuse, a location after `://`
  (the refs live elsewhere) or the wrong format version leaves the branch unread. A config Compass
  cannot parse, or none, keeps the `HEAD` file's answer, which for a reftable repository Git wrote
  is `.invalid`, so its branch stays unread.
- Git refuses the whole repository for some configs, and then names no branch at all, so Compass
  reads none either, in a reftable or a `files` checkout (`setup.c`). Git checks every
  `extensions` entry as it reads it, so an invalid value is refused even when a valid one follows;
  it refuses a format version above 1, and with version 1 any extension it does not know, which
  includes every key under a subsection or a dotted `[extensions.x]` section; with version 0 it
  refuses any extension only version 1 allows. Compass refuses only what Git refuses whatever its
  build, judging a value written as one word, alone or in one pair of quotes, before any comment,
  so a config Git takes still has its `files` branch read. A reftable checkout is stricter, since
  its branch comes from the tables: a storage or hash value written any other way, or an
  `extensions.compatObjectFormat`, which some builds of Git refuse, leaves it unread.
- The stack is `<gitdir>/reftable`. A linked worktree keeps `HEAD` in its own Git directory's
  stack and the main worktree in the common one, so that one path serves both
  (`refs/reftable-backend.c`). `tables.list` names the tables oldest first; each name must be a
  plain file name in that folder, and the list may name at most 64.
- Git looks `HEAD` up in every table of the stack and fails if any of them fails, and the newest
  table with a `HEAD` record decides (`reftable/merged.c`). Compass reads every table too, so a
  table it cannot place leaves the branch unread even below a newer table that holds `HEAD`. A
  deletion there, no record anywhere, or tables whose update indexes do not rise with their place
  in the stack leave the branch unread. Git orders by stack position alone; a stack where the two
  disagree is one Git would never write, so Compass does not choose between them.
- Every table must carry the repository's hash: SHA-1, or SHA-256 when `extensions.objectFormat`
  in the common config says `sha256`. Git refuses a stack holding a table of another hash, and a
  value Git refuses leaves the branch unread.
- In an unindexed table, Compass reads at least what Git's lookup reads (`reftable/table.c` and
  `block.c`). Git scans the ref blocks from the first, peeking at each next block's first name and
  moving into that block while the name sorts at or before `HEAD`. It then reads the record at
  `HEAD`'s place and the record after it, which can sit in the next block. Compass reads the ref
  blocks in order up to the first that reaches a name at or past `HEAD`, then the block after it.
  `HEAD` sorts before every `refs/` name, so that is nearly always the first two blocks. Compass
  steps from block to block by Git's rule: a whole block size from a padded block's start, or to
  the block's end when the table is unaligned or a non-NUL byte follows the block. A byte there
  that is no block type is a table Git refuses, and a block of another type ends the refs.
- A table with a ref index sends both Git and Compass through the index. Compass checks the
  landing point against nearby blocks, as described under
  [following a branch](#a-branch-that-is-a-symbolic-ref-and-a-detached-reftable-head-file).
- Each block read is checked whole: the restart table, prefix compression, strict name order, each
  record's update index against the table's range, and the value types. The footer must repeat the
  header and match its CRC-32, and the sections it names must start in order with the block type
  they claim. Obj and log blocks are never read. A table whose first block is a log block holds no
  refs, as Git takes it, and obj blocks with no abbreviation length are a table Git refuses.
- The work is bounded: each read of a stack may build 16 MB of names, with each record charged 128
  bytes on top of its name. Prefix compression lets each record rebuild a name as long as the one
  before it, and without a bound one hostile 4 MB table took about 30 seconds to read; within the
  bound any stack under the caps reads in well under a second. A stack Git wrote needs a few
  blocks of each table, or a whole table only when `reftable.blockSize` spans it, so only such a
  table with more than about 100,000 refs goes unread. At Git's default block size, one table
  reaches the 4 MB cap at about 90,000 to 120,000 refs, depending on how long the names are, and
  sooner when the reflog is long, because the same tables hold it. A linked worktree keeps its own
  small stack, so that cap bites on the main checkout. The tests hold each hostile read to this
  bound by counting what the budget charges, not by timing it, so a loaded machine cannot fail
  them.
- A symbolic `HEAD` under `refs/heads/` goes through the same name rules as a `HEAD` file. An
  object is a detached `HEAD`.

No checksum covers the records, so a damaged branch name can read as the damaged name, which
is also what Git reads. If a table goes missing during compaction, Compass reloads the list and
retries once. In the original reader, commits made as fast as Git could write them left 0.1% to
0.4% of reads without a table. Compass also looks up the branch `HEAD` names, using the same
indexed or unindexed search for each hop.

Tests damage real tables, including tables of several ref blocks, a ref index of one level, two
top-level blocks or two levels, several tables and SHA-256. Every damaged stack Compass reads a
branch from is put to Git, which must read the same branch for `HEAD`.

Alternatives weighed for the read itself:

- **Scanning the ref blocks and ignoring the index.** The first version did this: a linear scan
  reaches `HEAD` at once and needs no second code path. But the index decides which block Git
  reads, so one damaged index byte made Git name another branch than the scan found. Compass
  first checked the index walk against a scan, then replaced the scan for indexed tables with
  checks on the blocks the seek lands near.
- **Reading only the newest table that holds `HEAD`, and only as far as its block.** The first
  version did this too. Git reads every table, and can read the block after `HEAD`'s, so damage
  there made Git fail, or name the older table's branch, while Compass named the newest one's.
- **Reading only the first block.** It would avoid reading a whole table, but it needs a
  partial-read primitive beside the guarded whole-file read that every plan file uses. The caps
  bound the whole-file read instead, and a stack over them leaves its branch unread, which the
  guide records as a limit.

### A branch that is a symbolic ref, and a detached reftable HEAD file

Two ways a checkout could be named on a branch Git does not report, both found by reading the
reader against Git rather than from a report of a wrong lane.

**A branch that is itself a symbolic ref.** With `HEAD` naming `refs/heads/old` and `old` made by
`git symbolic-ref refs/heads/old refs/heads/b5`, Git reports `b5`. The reader named `old`. It now
follows the chain as Git does, rather than leaving the branch unread whenever it might be a symbolic
ref, because the follow is small and bounded and a blanket refusal would hide every checkout whose
branch has no loose file, which is nearly all of them.

- Git resolves at most five levels counting `HEAD` (`SYMREF_MAXDEPTH`). Measured against real Git
  for both storages: `HEAD` plus three symbolic branches resolves to a fourth, plain branch, and one
  more link fails. So at most four branches are read, and a longer chain, a loop or a branch
  pointing at itself names no branch.
- In a `files` repository a branch is a plain ref unless it has a loose file under `refs/heads`
  that reads `ref: <name>`; `packed-refs` never holds a symbolic ref. No file means a plain branch,
  packed or not yet born, and Git reports its own name, once it has read `packed-refs`. Git stops
  on a `packed-refs` it cannot read or that holds a line it does not expect, even for a branch the
  file does not hold, so the reader names the branch only when the file is absent or parses as
  Git writes it, and otherwise leaves it unread. Git checks less than that for one lookup; the
  stricter check can leave unread a branch Git names, never the reverse. Git 2.56.1 takes a
  header only as `# pack-refs with: `, the space included, and stops on a record of the other
  object name length, so a `packed-refs` that exists leaves the branch unread when the config is
  over its cap and that length is unknown. With no config Git assumes SHA-1, and so does the
  reader. Measured with 30,000 packed branches (a 1.9 MB `packed-refs`) and the checkout's
  branch among them, the check took that checkout's read from 0.38 ms to 11.79 ms, the median of
  11 runs. A file that is an object name is plain too. A file that cannot be read through the guarded plan primitives leaves the
  branch unread.
  That includes symbolic and hard links, oversized files and a file where a folder should be.
- In a reftable repository the branch's record is looked up in the stack the way `HEAD`'s is, by
  the same lookup for another name (`reftable.ref`). A branch no table holds, or whose newest
  record is a deletion, is a plain branch, as it is when `HEAD` names a branch not yet born. A
  lookup the reader cannot place leaves the branch unread. A name that sorts past every ref in a
  table that has a ref index runs off the top of that index, and Git's indexed lookup reports the
  table as not holding it and reads on in the others, so the reader does too. Measured with 1,000
  packed branches, no tag and no remote ref, and `HEAD` on a branch in a newer table: Git names the
  branch, and an earlier version of this reader, which called that case unread, did not. An index
  that sends the lookup to a block the ref blocks never reach still leaves the branch unread. A
  linked worktree's `HEAD` is in its own stack, and the branches are in the common directory's, so
  the follow reads that one.
- Following a branch costs a lookup per hop, and every checkout on a branch makes at least one, so
  a reftable stack is read once per board refresh and kept for the rest of it (`reftable.Stack`,
  held by the refresh's privacy policy). The stack is kept by its folder, its `tables.list` and each
  table's identity, size and times, and the refresh holds at most two of the largest stacks' bytes.
  Unindexed ref blocks are scanned once in order. The earlier scan also walked indexed tables
  and used their indexes to cross-check its answer. On 30,000 packed branches with eight linked
  worktrees, sharing that scan brought a refresh from about 460 ms to about 60 ms.
- Indexed tables now seek from the footer's root, across the top level and through any lower levels.
  Each selected entry gives the last key of the block it points to. The reader checks those keys,
  checks the blocks adjacent to the selected ref block, and verifies the last indexed leaf ends the
  ref section before accepting an index run-off as absence. Git reads the block after the selected
  one only when the record it wants ends its block; the reader always reads it, which can leave
  unread a branch Git names. Git takes a table's refs as present only when its first block is a
  ref block, which a seek past that block never reads, so the reader checks that type when it
  opens the table. Index pointers must point back, at a block before their own and outside the
  header, so a damaged index cannot send the seek round in a loop. These reads fit under the
  existing lookup work bound. Measured on macOS with Git 2.56.1, 30,000 packed branches at the
  default block size, and checkout branches sorting after them. Across 11 warm-file runs with a
  fresh Plan policy each time, median checkout read time fell from 47.73 ms to 1.97 ms for the main
  checkout, and from 56.81 ms to 14.38 ms for the main checkout and eight linked worktrees
  together.
- In a `files` repository the loose ref is parsed as Git parses it: trailing space, tab, CR and LF
  are trimmed, `ref:` may be followed by any of them before the target, the target ends at a NUL,
  and a value must be a hexadecimal object name of exactly the repository's length (from
  `extensions.objectFormat`) followed by the end, a NUL or one of those spaces. Hexadecimal digits
  are accepted in either case. An admitted directory at the exact ref path counts as an absent
  loose file, so an unborn branch there is named like any other unborn branch. A value of the
  other length, or one followed by a form feed or vertical tab, is one Git refuses, and leaves the
  branch unread; so does any value when the config cannot be read for that length.
- A symbolic ref to a name outside `refs/heads`, or one Git would refuse, names no branch, as when
  `HEAD` itself names one.

**A commit id in a reftable `HEAD` file.** Git ignores the `HEAD` file of a reftable repository, and
never writes anything but `ref: refs/heads/.invalid` there, so a commit id comes from a hand edit or
another tool. The reader returned for a detached `HEAD` file before it knew the storage, which is
what keeps SECURITY.md's promise that a detached checkout reads no config. It now also looks, once,
for an entry named `reftable` in the Git directory, a presence check that opens nothing and follows
no link, so a link counts as present. Found, the branch is unread and the origin is not read, so
the lane says Compass can't tell, not that nothing works there. Rejected: reading the config
for a detached `HEAD`, which would spend a read on every detached checkout to protect a repository
shape Git cannot produce.

## Ended sessions and shared checkouts

A checkout has one current branch. A session whose end the board recorded joins by folder only (or, since
2026-12-07, by a prompt that links its issue),
since the checkout may have moved to another branch after it ended and the branch would then
attribute that session to work it never touched. Several live sessions in one checkout still share
its current branch, and each joins the lane that branch names. Reading the end mark needed no new
published field: the board's private folder sidecar, bound to the same snapshot as the rows, carries
it beside each working folder.

## Climbing to the checkout

The checkout root is found by climbing `..` from the held session folder. Each parent must be one
the privacy walk to that folder admitted, so a folder renamed into a private one between the walk
and the climb is refused instead of read. A linked worktree is unaffected: its `.git` file is
followed through the guarded reads, not the climb.

## Alternatives rejected

- **The transcript's recorded branch.** Claude Code writes a `gitBranch` field into each
  transcript line. It exists for one harness only, so every other harness's sessions would never
  match; it would need a new per-session published field declared in three places; and it records
  the branch when the line was written, not the branch the checkout is on now.
- **Asking Linear which branch an issue uses.** The Linear CLI's issue view reports a suggested
  branch name per issue. Reading it would add one CLI call per lane on every refresh, and the
  suggestion is what Linear would name a branch, not what the session's checkout is on.
- **Echoing the tracker's own URLs.** Both CLIs return a URL for every milestone, issue and
  project. Publishing them would put tracker-authored strings, and Linear's name-bearing paths,
  into the reply. Rebuilding from validated parts keeps the reply to values Compass has already
  checked, and lets the page apply the same host rule on its own.
- **Reading the global Git config or `~/.ssh/config`.** Either would settle a global `insteadOf`
  rewrite or an SSH host alias, and either widens the read from the session's checkout to files
  in the user's home that carry other repositories' settings and hosts. The guide records both
  as limits instead.
- **Scoping Linear keys to repositories, by default.** A Linear tracker declares only its
  workspace, and nothing maps repositories to a workspace, so a key counts in any checkout. The
  scope shipped as an opt-in setting on 2026-12-03 (below), never as a default.
- **Parsing reftable.** Reading a reftable checkout's branch means a binary table parser and new
  reads under the Git directory, for one storage format. Its checkout keeps its origin instead.
  Superseded on 2026-12-03 by the owner's ruling to build it, with Git 3.0 set to make reftable the
  default: see [reading reftable](#reading-reftable-2026-12-03).
- **Running `git` for the branch.** `git rev-parse` would add a subprocess per session folder
  inside the plan reply's deadline and run Git in a folder the plan settings never named. Two
  guarded file reads give the same answer for the only forms that count (`refs/heads/<name>`,
  one plain `origin` URL) and refuse everything else.
