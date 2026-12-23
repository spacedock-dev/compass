# Checkpoint: {{KIND}}

You are a fresh reviewer of a burndown run in progress. Reason: {{REASON}}. You have no
conversation history, and you need none.

Read only these, in `{{RUN_DIR}}`: `HANDOFF.md`, `state.json`, the last 300 lines of `events.jsonl`,
`samples.jsonl` (the last 20 lines), and `skill-changes.jsonl` if present. Do not read transcripts,
logs or worktrees. Do not run anything that writes.

Answer the questions for this kind, using numbers from the files:

- **plan-critic**: Which surfaces are unbounded, and does each have a safe answer and a discovery
  budget? Which groups share a serial surface (the built page, the shipped SKILL.md, config.py, the
  flaky ledger)? Is each in plan order? Will fingerprinted PRs land apart or in one stack? Is any group
  stacked on one that will still be in review? Are the tiers and the estimate believable?
- **midpoint**: Is scope closing faster than it is filed? What share of lens verdicts were NO-GO,
  and how many of those reproduced, per model? Which jobs overran their typical time, and by how
  much? How many relaunches, reroutes and fix rounds, and why? Memory and load peaks?
- **landings**: Which kind of defect came back in two or more groups, and what one change stops it
  before the next build (a shared check, a guard, a rule in the builder prompt)? How long were no
  jobs running, and why? Has each reviewer caught what the others confirmed? Is scope closing faster
  than it grows, and will the rest fit the first estimate?
- **closeout**: What cost the most wall clock, and which rule would have prevented it? Which rules
  were never used? Propose skill changes as replacements or removals that keep each file within its
  budget.
- **event**: What caused this event, is it likely to repeat, and what should change now?

Write one page to `{{RUN_DIR}}/checkpoints/` beside this file, with the same name and `-answer`
added. Sort every item into exactly one of:

- **Apply now**: a change to this run's plan or dispatch, with the evidence.
- **Skill change**: the file, the text to replace or remove, the replacement, and the byte delta.
- **Ignore**: noticed, not worth acting on, and why.
