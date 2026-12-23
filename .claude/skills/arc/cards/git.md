# The arc in plain Git

ARC needs no tool beyond Git (2.45 or newer here). `arc.py` runs these steps with more checks.
Run them from the root of the checkout that holds `arcs/`.

## The record

```bash
git worktree add --orphan -b arcs arcs                         # once per clone
cp .claude/skills/arc/templates/arc.md arcs/<arc>.md
git -C arcs add <arc>.md && git -C arcs commit -s -m "<arc>: <what changed>"
git show arcs:<arc>.md                                         # from any other worktree
```

## An intent's own line

```bash
W=.claude/worktrees
git fetch origin main
git worktree add --no-track -b arc/<arc>/<intent> $W/arc-<arc>-<intent> origin/main
```

With a need, start from `arc/<arc>/<need>` in place of `origin/main`, and record
`git rev-parse arc/<arc>/<need>` as the base of the range.

`git log --oneline <base>..arc/<arc>/<intent> ^origin/main` must list this intent's
commits, all of them and no others. `git diff --name-only <base> arc/<arc>/<intent>` must list none of
the three built page files. If it does, put them back and commit:

```bash
web=compass/skills/compass/compass_runtime/web
git -C $W/arc-<arc>-<intent> restore --source=<base> --staged --worktree -- \
  $web/react.html $web/react.integrity.json $web/react-licenses.txt
```

Three other files are only partly derived, and the rest of each may be the intent's own work. Undo just
that part by hand: `parser_stamps` in the qualification fixture, new stamp entries in
`scripts/codex_case_source_compat.py`, and the growth sentence and bound in
`docs/design-sample-session.md`.

## Compose

Start from `main`, then add each intent: needs first, then row order.

```bash
main=$(git rev-parse origin/main); acc=$main
base=$(git merge-base "$main" arc/<arc>/<intent>)              # with a need: the recorded base
git merge-tree --write-tree --name-only --no-messages --merge-base="$base" "$acc" arc/<arc>/<intent>
```

- Exit 0: the one line printed is a tree. Set `acc` to it and go on to the next intent.
- Exit 1: a conflict. The first line is still a tree, with conflict markers in it. Do not use it. The
  other lines are the files. Leave this intent out and repair it.
- Any other exit is an error.

Always pass `--merge-base`. After a need lands by squash, the base Git finds by itself gives a false
conflict. Git does not notice a need you left out, so read the Needs column.

## Repair a conflict

Repair the later intent on its own line, in one of two ways:

- Take the colliding edit off this line and commit. The two intents stay independent.
- If this intent must have that edit, merge the other one into this line, fix it and commit:

```bash
git -C $W/arc-<arc>-<intent> merge arc/<arc>/<other>
```

After the merge, write `<other>` in Needs and its tip as the base of the range, or neither can join a
preview. This intent can no longer land before `<other>`. Tell the owner.

When it collides with `main` and has no need, merge `origin/main`; Range stays as it is. When its need is
still open and this line has taken in a later `main`, merge the need's tip into this line too.

When its need has landed, do not merge `main` directly. Compose the intent alone on `main` with the
recorded base, then commit that tree. If that exits 1, use its marked tree as `acc` here, and only here:
after `read-tree`, fix the listed files in this worktree and `git add` them before the commit. The base
is now that `main` commit:

```bash
git -C $W/arc-<arc>-<intent> merge --no-ff --no-commit -s ours origin/main
git -C $W/arc-<arc>-<intent> read-tree --reset -u "$acc"
git -C $W/arc-<arc>-<intent> commit -s -m "<intent>: take in main"
```

## Preview

```bash
git worktree add --detach $W/arc-<arc>-preview origin/main     # once
git -C $W/arc-<arc>-preview read-tree --reset -u "$acc"        # every time
```

In it, run `pnpm install --frozen-lockfile --ignore-scripts` and `pnpm build`, then restart the
board, which reads the page only when it starts. Never link another worktree's `node_modules`. Give
the board an empty home, or it uses the owner's saved state and sessions:

```bash
ISO=<empty directory>; PY=$(python3 -c 'import sys; print(sys.executable)')
SEAT=$ISO/.claude/projects/-Users-dev-repos-acme-dashboard
mkdir -p $SEAT && cp sample-session/milestone-session.jsonl $SEAT/c257dd68-f2eb-4148-ac10-abe643ffad7c.jsonl
env -i PATH=/usr/bin:/bin:/usr/sbin:/sbin LANG=en_US.UTF-8 HOME=$ISO COMPASS_HOME=$ISO/.compass \
  $PY compass/skills/compass/server.py --port 4870 --daemon --window-hours 100000 \
  --no-observer-model --no-usage --no-update-check --no-reach --no-focus --quiet-hours 00:00-23:59
```

Stop it with the same `env` prefix and `$PY compass/skills/compass/server.py --port 4870 --stop`.

`arc.py` leaves a worktree it did not make alone, so remove this one before you go back to the script.

If somebody edited the preview, move the edit to the intent's line before you build again. Stage nothing
in the preview first: its index still holds the tree it was built from. `<file>` is each edited file:

```bash
P=$W/arc-<arc>-preview
tree=$(git -C $P write-tree)
git -C $P add -N -- <file>
git -C $P diff --binary $tree -- <file> > <absolute scratch dir>/edit.patch
git -C $W/arc-<arc>-<intent> apply --3way <absolute scratch dir>/edit.patch   # then commit it there
git -C $P restore --source=$tree --staged --worktree -- <file>
```

## Candidate

Compose only the chosen intents and their needs into `acc`, then:

```bash
C=$W/arc-<arc>-candidate
git worktree add --detach $C origin/main                       # once
git -C $C switch --no-track -C land/<arc>/<name> origin/main
git -C $C merge --no-ff --no-commit -s ours arc/<arc>/<intent> # name every intent in it
git -C $C read-tree --reset -u "$acc"
```

For a later candidate of the same pull request, also name `origin/land/<arc>/<name>` in the merge, so
the push needs no force. Build the page and write the other derived files, then:

```bash
git -C $C add -A
git -C $C diff --cached --name-only "$acc"                     # derived files only
git -C $C commit -s -F <absolute path of the message file>
git -C $C log -1 --abbrev=12 --format='%t on %p'                # its name: the first two hashes
git diff --stat origin/main land/<arc>/<name>                  # the real diff
git -C $C push -u origin land/<arc>/<name>
```

To try it, start the same board in `$C` on port 4871 with another empty `ISO`. `arc.py land`
accepts only a candidate that `arc.py candidate --seal` made. Land this one by the steps
below.

## Compare

Before the queue, run `git fetch origin main`: `git rev-parse origin/main` must still be B. If it moved,
make a new candidate and ask again, because only the script may carry a yes over. After the
decision, with the required checks green, enqueue the exact head with
`gh pr merge <pr> --squash --match-head-commit <sha>`. Before they are green, that command arms the
pull request to enter later by itself. Then, about every 15 seconds until it lands:

```bash
ref=$(git ls-remote origin 'refs/heads/gh-readonly-queue/main/pr-<pr>-*' | cut -f2)
git fetch origin "$ref"
git rev-parse 'FETCH_HEAD^{tree}' 'FETCH_HEAD^'                # must be T, then B
```

An empty `ref` means nothing is built yet, or it has left the queue. It is not a match, and the
fetch would then get the default branch, so stop there. If either line differs, take the pull
request out, and confirm that it is gone:

```bash
id=$(gh pr view <pr> --json id --jq .id)
gh api graphql -f id="$id" -f query='mutation($id:ID!){dequeuePullRequest(input:{id:$id}){clientMutationId}}'
```

After it lands, run `git fetch origin main`: the merge commit's tree must be T.

## Clean up

```bash
git worktree remove $W/arc-<arc>-<intent>
git branch -D arc/<arc>/<intent>                               # landed and compared only
```

An intent that needed this one still holds its commits, so its recorded base stays good.
