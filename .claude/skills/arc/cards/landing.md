# Land a candidate

`$A` is `python3 .claude/skills/arc/scripts/arc.py`. T is the candidate's tree and B is the `main`
commit it was built on. Its name is `<tree12> on <main12>`, in every cell and every question.

## 1. Build the candidate

- Invoke `sync-docs` on the intent's own line first. A doc fix made later is a new candidate.
- `$A candidate <arc> <intent>...` takes those intents and what they need, nothing more. It refuses
  a conflict, and an intent that needs a kept one. Repair those on the intent's line.
- Write the derived work it lists: parser stamps by the rule in
  [the abstention README](../../../../docs/abstention/README.md#changing-a-runtime-file-in-the-codex-parser-fingerprint),
  and the growth sentence and bound in `docs/design-sample-session.md`. Edit nothing else there. The
  seal refuses while the page is over its bound, and only warns about a stale stamp.
- `$A candidate <arc> <intent>... --seal -F <message file>` commits it on `land/<arc>/<name>` and
  prints its name, the hand-written derived work, the real diff and the CI lanes. `--name` sets
  `<name>`; pass it again for later candidates and for `--serve`.

Land intents together when they are ready together: one candidate, one check, one decision that names
each. If one is ready sooner, land the small one first, or wait and land both. An intent whose need
has not landed takes the need with it. Use one pull request, never a stack: 3 of the last 23 stacks
landed only in part.

## 2. Choose the path from the real diff

If the intent grew past its purpose, first ask whether part of it is its own intent. Then write the
Path cell. It may change until the landing, on the same line and pull request. Files marked `(built)`
do not count here, because the candidate step wrote them.

| Path | Choose it when | Verdicts it requires, and who owns them |
|---|---|---|
| A simple pull request | Small and clear, and [Calibrating Effort](../../../../AGENTS.md#calibrating-effort) asks for self-verify or one lens | Your read of the whole diff or that lens, and the required checks |
| A development workflow | Security, credentials, data loss, a conflict-prone surface, or anything else that table gives two or more lenses | The lenses, and the arbiter where [the review card](../../burndown/cards/review.md) asks for one |
| A different workflow | A release, a documentation pass, a scored qualification | [compass-release](../../compass-release/SKILL.md), [sync-docs](../../sync-docs/SKILL.md), or [the abstention procedure](../../../../docs/abstention/README.md) |
| No landing | An experiment, a private tool, a negative result | The owner accepts a finding, or keeps the intent |

A green check of the arc never stands in for a verdict the path requires. If the workflow's own gate
was a person's decision on this candidate, record that one and do not ask twice.

### Using burndown's cards for one candidate

Fill the [lens](../../burndown/templates/lens.md), [arbiter](../../burndown/templates/arbiter.md) and
[fix-round](../../burndown/templates/fix-round.md) templates and give each to a subagent. RUN_DIR is one
scratch directory for the whole arc, because it holds the suite lock. Put a filled copy of
[agent-rules.md](../../burndown/templates/agent-rules.md) in its `templates/` folder first: all three
tell the subagent to read it there. HEAD is the sealed commit and BASE is B. Follow the review card, except:

| The card says | Here |
|---|---|
| Lens count from the planned tier | Count them from the real diff |
| One lens round, no second pass | Still one round, and every new candidate gets every probe again |
| Freeze the group while a lens reads | Only the candidate is frozen. The intents and the preview go on |
| `dispatch.py`, `run_state.py`, group stages | Skip them. They would be a second record |

From [the land card](../../burndown/cards/land.md) take only "Titles and bodies". Its arming, stack
and ejection steps queue a tree nobody decided on.

## 3. Check it

1. Push `land/<arc>/<name>` and open a draft with `gh pr create --draft --title <title> --body-file
   <file>`. CI runs on drafts. `python3 .claude/skills/burndown/scripts/watch_pr.py
   spacedock-dev/compass <pr>`, without `--arm`, follows it.
2. Get the path's verdicts on this candidate. A fix goes on the intent's line, then back to
   [step 1](#1-build-the-candidate).
3. Write the Check cell: the name, each check and verdict with what it found, and what did not run. The
   required gate can be green while macOS jobs never got a runner. Those are "not run". `land`
   refuses the words NO-GO and FAILED here, so settle those first, and never write "0 failed".
4. Resolve every thread, then `gh pr ready <pr>`. That does not start CI again.

## 4. Ask

`$A candidate <arc> <intent>... --serve` runs the sealed candidate on its own board, port 4871, beside
the preview. `--stop` stops it. Ask once, after the checks finish, in plain text:

```text
Candidate <tree12> on <main12> of <arc>: <what a person will see that is different>.
It lands: <intent>, <intent>. Try it: <link or command>.
Checks on it: <what passed>. Did not run: <what, and why>.
Path: <path>, because <what in the diff>.
I recommend <landing it / waiting>, because <reason>. Land <tree12> on <main12>?
```

A plain "yes" to that question is a decision. Copy the words into the Decision cell after `land`, or a
refusal after `no`, and commit the record. "Looks good" about a preview decides nothing, because the
preview is another candidate.

## 5. Land and compare

`$A land <arc> <pr>` prints each Path, Check and Decision, and refuses unless they, the pull request and
`main` agree on T and B. **It does not read verdicts:** confirm first that the Check cell holds every
one the path requires. It enqueues once, compares each commit the queue builds, and takes the pull
request out if one differs. Run it in the background with its output in a file, because a landing takes
5 to 45 minutes. Stay until it says `LANDED SAME`.

- If the watcher is lost (exit 5), run the `$A compare` line it printed at once. A queue commit can land
  within 5 minutes of being built. On `DIFFERENT`, take the pull request out by hand with the call in
  [plain Git](git.md#compare). That call has not been used here yet, so confirm that the entry is gone.
- `NOT BUILT YET` and `NOT QUEUED` are not passes. Ask again.
- After a failed queue check, a workflow puts the pull request back once with no person involved, and
  `land` keeps comparing. The decision holds while T and B do. Add the failure to the Check cell and
  tell the owner before you run `land` again.
- Push no release tag while a candidate is queued. A release moves `main`.
- On `LANDED DIFFERENT`, tell the owner at once what entered and how it differs from T.

## When `main` moved

Seal again. The script prints one of two answers, under
[the owner's exception](../SKILL.md#ours-not-arcs):

- `decision carries over`: put the cell text it prints in the Decision cell. Tell the owner how far
  `main` moved, which generated files were ignored, and whether the built page or any hand-written
  derived text differs.
- `needs a new decision`: ask as in [step 4](#4-ask), and start with what it says changed.

Either way the check starts again. Run the path's checks and rerun every lens probe on the new
candidate, and write a new Check cell. Tell the owner which readings were made on the earlier one.

While the owner is away, do not chase every move of `main`:

- They had said yes to an earlier candidate: seal once to learn whether it carries. If it does, check
  the new candidate and land it without waking them, then tell them.
- It does not carry, or they had not answered: leave the old Decision cell as it is, say so once, and
  go on with other intents. Seal again when they can answer.

Until the new checks finish, the Check cell is `not run`.

## After it lands

1. Set the State to `landed <date> #<pr>`, update Next landing, and commit the record.
2. Run `$A preview <arc>` again on the new `main`. The other intents go on from where they are.
3. Remove the intent's worktree and branch in [plain Git](git.md#clean-up). `wt.py remove` may refuse
   it, because the merged pull request was on the `land/` branch.

## No landing

It is an equal choice, and needs no pull request. Tell the owner what was learned and show the
evidence. The intent stays `open` until they answer. Record their words in the Decision cell, with the
candidate they looked at or `no tree`, and set the State:

- `finding`: the answer was the result, a negative one included. Write it in the Check cell.
- `kept`: used on purpose and never landed. The owner's words must say why.
- `dropped`: no longer wanted.

Remove the worktree of a finding or a dropped intent, and keep its branch.
