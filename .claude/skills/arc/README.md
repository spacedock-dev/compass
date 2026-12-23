# arc

An arc is ongoing work with one purpose, such as "every reading Compass gives is true". You don't
write the list of issues first. Pieces turn up as you go, and each one lands when it is ready.

ARC is the team's model for working this way with agents. It describes four ways to work, and this
skill implements the fourth, the flexible arc. Agents follow [SKILL.md](SKILL.md). This page is for
the person asking.

## When to use it

| You have | Use |
|---|---|
| A purpose, and you expect to find the parts along the way | `arc` |
| A finished list of issues to close | [`burndown`](../burndown/SKILL.md) |
| A request that should become such a list | [`project-planning`](../project-planning/SKILL.md) |

## How it goes

1. **Open it.** You give the purpose. The agent drafts the one metric it should move and starts a record.
2. **Say what you want next.** Each piece is an intent, built on its own branch. At most five are open
   at once, unless you set another cap.
3. **Try it.** "Show me" builds every open intent together on current `main` and gives you a link.
4. **Decide.** When a piece is ready, the agent builds the exact version that would land, checks it and
   asks you once. Nothing enters the merge queue without your yes to that version.
5. **It lands.** The agent compares what the queue builds with what you approved, and takes the pull
   request out of the queue if they differ.

If `main` moves after your yes, the agent builds a new version and runs the checks again. Your yes
carries over only when `main` changed none of the source files your piece changes. Otherwise it
asks you again.

"Looks good" about the preview lands nothing. To land a piece, say yes when the agent asks about it.

## Example prompts

These use subjects from this repository's past projects. Those ran as fixed lists of issues; the
prompts show how the same work could start or continue as an arc.

**Open an arc** (from Truthful readings)

> Open an arc: every progress check says something true, with a next step the reader can take. Start
> with a met goal that reads Can't tell because the model cited only the agent's messages.

**Open one with a number to move** (from User docs)

> Open an arc for the user docs: a new reader gets from the README to a first progress check without
> help. Measure it by having a cold reader try, and count where they get stuck.

**Add an intent** (from Compass for Paseo)

> Add an intent to the readings arc: the Paseo panel says to wait until tomorrow, but the daily limit
> is a rolling 24 hours. Say when the next check is possible.

**See the work running** (from Work map)

> Show me the Work map arc. I want to try the calmer item details panel and the shorter By status
> columns together.

**Land a piece**

> The item details panel is ready. Get it ready to land and ask me.

**Check in**

> What state are my arcs in, and what hasn't been checked or decided?

**Pause, drop or close**

> Pause the user docs arc until the next release.

> Drop the shorter columns. Seeing every card matters more.

**Better as a burndown:** Smaller modules already has a set list of files to split, so ask for
"burn down the Smaller modules milestones" instead.

## Good to know

- Records live in `arcs/`, on a local branch that Git keeps apart from `main`. This repository is
  public, so the agent pushes that branch only if you say so.
- The preview runs on sample data, with model calls, usage reads and live hooks off.
- It needs Git 2.45 or newer, and `gh` to land. [cards/git.md](cards/git.md) has every step in plain
  Git, if you would rather not use the script.
- As of 2026-12-23 no arc has landed through the real merge queue yet. The landing step was tested
  against a stand-in for GitHub, so watch the first one.
