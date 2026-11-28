## Summary

<!-- What does this change and why? -->

## Test plan

- [ ] Ran `python3 scripts/pre_pr.py`, which runs the checks from `AGENTS.md` § Pre-PR Checks that this change's lanes can fail (the frontend steps and Storybook stories for any UI change), and it is clean. A prose-only diff is not exempt: it still runs the dashboard suite, because the `validate` check is unfiltered and runs it too
- [ ] For UI changes, the first layer uses plain words from the [Calm Compass glossary](../docs/design-calm-compass.md#glossary), technical detail is one step down, and a Storybook `play` assertion proves what the reader sees.
- [ ] Preserved Python 3.12 compatibility; CI's `runtime-floor` job launches the shipped entry point on that floor
- [ ] Invoked the `sync-docs` skill — the doc updates for this change ride in this PR, or there was nothing to reconcile
- [ ] Behavior changes to `server.py` or `compass_runtime/` include a regression test
- [ ] No version field was touched (`version-guard` fails any PR that bumps one)
- [ ] The hand-written CSS record matches the rules and respects the actual PR base
- [ ] PR title, user-facing docs and proposed release text follow the [public documentation rule](../AGENTS.md#public-documentation-and-release-notes), including copied or generated sections. Internal traceability stays in this PR body or development records.
- [ ] Commits are signed off (`git commit -s`, DCO)

<!-- If this closes an issue, one line per issue — a comma-separated list does not autoclose: -->
<!-- Closes #NNN -->
