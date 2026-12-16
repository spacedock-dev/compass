# Approve Codex lifecycle hooks

## Before you start

- Codex with the Compass plugin installed. [The install table](../../README.md#install) lists every way.

Codex runs Compass's hooks only after you trust them, and skips untrusted ones silently,
so Codex sessions stay scan-only until then. On Codex 0.177.4:

1. Start `codex` interactively. `codex exec` cannot answer the review.
2. At **Hooks need review**, choose **Review hooks** and read each command.
3. Choose **Trust all and continue**. It covers every listed hook, other plugins' included.
   **Continue without trusting (hooks won't run)** leaves Compass's skipped.

The wording comes from the release's binary, not a live run. `--dangerously-bypass-hook-trust`
skips the review for one invocation and saves no trust; the offline parent-variable measurement
used it. Steps: [notifications.md](../../compass/skills/compass/reference/notifications.md#codex).
