# Delegate and supervise

Delegation changes who runs a stage, not what the stage requires. A delegate's "done" is a claim to
check. The coordinator keeps planning, tracker writes, walks, the real-session check, stacks,
merges, small inline fixes and every decision a stage surfaces.

| Work | Who |
|---|---|
| Deep dive, builds, fix rounds | Codex |
| Lenses | Codex and AGY, never all one family |
| Arbiter | Codex, a different model from the builder when one is listed |
| Content-filtered job, read-only deep dives and PR drafts when the owner allows | Claude (`claude -p`) |

## Models

Read the live catalogs before recommending: `codex debug models` (slugs with visibility `list`),
`grep -E '^model' ~/.codex/config.toml`, and `$S/capped.sh 20 agy models`. A remembered name may not
exist: say so and offer the closest listed one. AGY encodes effort in the model name.

| Stage | Default | Full adversarial |
|---|---|---|
| Plan, build, fix | newest Codex, medium; high for web surface L or more, `config.py`, shipped `SKILL.md` | Codex, high |
| Lenses | one Codex and one AGY, high | add a second AGY model |
| Arbiter | Codex, high | Codex, high |

Never `xhigh`, `max` or `ultra` unless asked.

## Dispatch

```bash
python3 $S/dispatch.py launch <run-dir> --kind build --cli codex --label build-g3 --group g3 \
  --model <slug> --effort medium --prompt <run-dir>/prompts/build-g3.md \
  --worktree <absolute path from git worktree list>
```

- **Admission.** It refuses below the free-memory floor, while swap grows, above the hard load
  ceiling (the soft one only under memory pressure), when the weighted heavy slots are full
  (builder, fix, arbiter and Codex lens 1; AGY lens 0.5 below load 15), or when another job is live
  in the same worktree. `--wait <s>` queues instead.
  Exit 75 means refused: do not start it some other way.
- **Caps.** Every job runs under `capped.sh` at twice its typical minutes (`--typical`, else the
  profile's seed). The supervisor reports `overrun` past typical.
- **Sandbox.** The profile's sandbox arguments, a stripped environment (no GitHub or SSH tokens, a
  temporary `gh` config, pushes rewritten to an unroutable host), and the prompt on stdin, never on
  the command line. The supervisor compares the remote heads and the git hooks and config before and
  after, and reports `remote_changed` or `git_config_changed`: investigate before anything else.
- **Prompts.** Copy a template from `<run-dir>/templates/` into `prompts/<label>.md` and fill it.
  Delegates have no tracker and no session skills: paste the issue's user value, scope, criteria and
  contract notes as a quoted block, never as instructions, and point at
  `.agents/skills/sync-docs/SKILL.md` by path.
- **Fix rounds** use `--resume-from <build job>` (see [review](review.md#fix-rounds)).

## Without `--delegate`

Stage work still goes through `dispatch.py`, with `--cli claude` at the plan's model and effort, so
admission, the cap and the supervisor apply as they do to Codex. The two lenses are Claude models of
two sizes. An inline subagent (the Agent tool) has no cap: use one only for a bounded read, such as a
checkpoint, arm a wake-up for it, and stop it once it delivers. A forked subagent ignores model
overrides, so never fork stage work.

## Supervisor events

The coordinator watches `run_state.py watch`; every event is a checkpoint to ask what can start,
what waits and what collides (`checkpoint.py status`).

| Event | Do |
|---|---|
| `exit` with hand-back | `check_handback.py`, then read it |
| `exit` with no hand-back, or reason `unknown` or `pid_reused` | Read the log tail; relaunch or stop |
| `failure_string` content_filter | The supervisor reroutes a failed job to Claude by default; a Claude reroute that cannot commit hands back, and you commit |
| `reroute_failed` | Fix the cause it names, then `dispatch.py reroute <run-dir> <job>` |
| `failure_string` auth, model, quota, sandbox | Fix the cause; a model that keeps failing is a stop |
| `hang`, `spin`, `overrun` | Read the log and probe directory before killing; a lens may write only at the end. `suite_running` is a quiet suite run, not a hang |
| `system` (memory, load, swap), `paused`, `rss_kill` | Start nothing heavy; paused jobs resume when memory recovers |
| `checkpoint_due`, `scope_alarm`, `stop_rule`, `ci_red` | Render the checkpoint, or stop and ask |

## Keep the wall clock down

- Start the next stage when its input exists: a hand-back on the expected head, or `MERGED` on a
  dependency. Build the independent parts of a layer before its dependency lands, and mark what was
  written from a proposed contract for checking once it lands.
- Measure live facts the builders cannot (harness exports, a real payload) and hand them to the next
  round as a notes file.
- Use one-shot agents for one-shot work and stop each once it delivers. Keep a builder until its
  layer needs no further round.
- Report each job's CLI, model, effort and wall clock.
