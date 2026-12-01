# Plan tracker links and the branch join

The Plan page links each tracker source and tracker lane to the page Compass read, and joins a
session to a tracker lane by its checkout's branch when no lane folder is declared.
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

## Why an empty list needs evidence

An empty `sessions` list would read as "nobody is on this". It is published only when the lane
could have been matched: it has an admitted folder, or some readable checkout had a branch that
could have named its issue. A GitHub lane counts only checkouts of its own repository as evidence,
since a branch in another repository can never name it. A checkout that could not be read might
name any tracker lane, so it turns "none found" into "can't tell" for every tracker lane rather
than hiding behind the other sessions. This is the "structurally-present default" rule in
AGENTS.md applied to a new field.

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
- **Running `git` for the branch.** `git rev-parse` would add a subprocess per session folder
  inside the plan reply's deadline and run Git in a folder the plan settings never named. Two
  guarded file reads give the same answer for the only forms that count (`refs/heads/<name>`,
  one plain `origin` URL) and refuse everything else.
