# Plan tracker links and the branch join

The Plan page links each tracker source, tracker lane and tracker ask to the page Compass read, and
joins a session to a tracker lane by its checkout's branch when no lane folder is declared.
[Tracker links](../SECURITY.md#tracker-links) and the
[session join](../SECURITY.md#plan-session-join) in SECURITY.md own the contract;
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

## Why an empty list needs evidence

An empty `sessions` list would read as "nobody is on this". It is published only when the lane
could have been matched: it has an admitted folder, or some readable checkout had a branch that
could have named its issue. A GitHub lane counts only checkouts of its own repository as evidence,
since a branch in another repository can never name it. A checkout that could not be read might
name any tracker lane, so it turns "none found" into "can't tell" for every tracker lane rather
than hiding behind the other sessions. This is the "structurally-present default" rule in
AGENTS.md applied to a new field.

The same rule covers every session Compass could not place. A lane whose declared folder was
refused might hold a session Compass cannot see. A session inside two lane folders, or on a branch
naming two lanes' issues, might be working on either. Each of those lanes says "can't tell" unless
another session joined it. A `HEAD` naming a branch Git would refuse, such as the `.invalid` a
reftable repository writes there, is a checkout whose branch is unread rather than a checkout on
no branch (see [the 2026-12-03 edge cases](#branch-matching-edge-cases-2026-12-03)).

"None found" is also worded for what it measures. A session on `main` is checked evidence, yet
its branch names no issue, so the lane says Compass found no session for it, not that nobody is
working on it.

## Branch matching edge cases, 2026-12-03

A review of the branch join found eight edge cases. Five changed the runtime, one changed the
wording of "Compass found no session for this", and one added a test that the ended mark comes from
the overlay pass. The [plan board guide](how-to/05-plan-board.md#linking-sessions-to-lanes) records
the limits that remain. Of the runtime changes, all but one make Compass claim less: a branch names
fewer issues, a checkout names fewer repositories, a marker hides more links, and a folder that
keeps refusing says "can't tell". The unread-branch change lets a lane say none was found where it
said "can't tell", and only for lanes that checkout could never have named.

- A number or Linear-shaped key followed by `.` names nothing, so `release/2.x` and `py-3.12` stay
  off lanes #2 and PY-3. Every form the guide documents still names its issue. A year or category
  prefix (`2024-cleanup`, `deps/3-bump`) still names that number: no shape tells it from
  `1180-links`, and a year rule would blind issues 1970 to 2099 in every repository that large. A
  GitHub number still needs a checkout of that repository and that issue as a lane.
- An `insteadOf` rewrite in the checkout's own config, or its worktree config, that covers the
  `origin` URL means Git fetches from somewhere else, often a fork, so that checkout names no
  repository, as an include already did. `pushInsteadOf` is ignored: it changes only where a push
  goes, and an HTTPS-fetch, SSH-push setup would otherwise lose its evidence.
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
  known origin makes no GitHub lane unsure, because the same checkout with a readable branch could
  never name one either. A `HEAD` that is neither a ref nor a commit, or none at all, still leaves
  the whole checkout unread: Git then passes over that folder to the checkout above, so its config
  says nothing about where the session works.
- A session folder that refuses its lookup used to leave every lane "not checked yet", which, for a
  folder that refuses at every refresh, was never going to change. It now publishes "can't tell"
  with no list, not even a partial one, and limits an ended session to lanes with a folder, since an
  ended session joins by folder only. "Not checked yet" now means only a cold snapshot, or a matched
  session the board does not list yet.

## Ended sessions and shared checkouts

A checkout has one current branch. A session whose end the board recorded joins by folder only,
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
- **Scoping Linear keys to repositories.** A Linear tracker declares only its workspace, and
  nothing maps repositories to a workspace, so a key counts in any checkout. A scope needs a new
  opt-in setting, left to a separate change.
- **Parsing reftable.** Reading a reftable checkout's branch means a binary table parser and new
  reads under the Git directory, for one storage format. Its checkout keeps its origin instead.
- **Running `git` for the branch.** `git rev-parse` would add a subprocess per session folder
  inside the plan reply's deadline and run Git in a folder the plan settings never named. Two
  guarded file reads give the same answer for the only forms that count (`refs/heads/<name>`,
  one plain `origin` URL) and refuse everything else.
