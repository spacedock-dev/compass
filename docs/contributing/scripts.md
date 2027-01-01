# Measurement scripts

These scripts are for measuring and researching Compass. None of them runs in CI, and you don't need
them for an ordinary change. Run them from the repository root.

| Script | Answers |
|---|---|
| `scripts/bench_collect.py` | What does reading sessions cost, in total and per harness? |
| `scripts/command_coverage.py` | Which commands do sessions run as checks, and which does Compass miss? |
| `scripts/capture_hook.py` | What does a harness lifecycle event mean, and when does it arrive? |
| `scripts/observe_journey.py` | What does a Compass server launch and connect to? |
| `scripts/derive_prompt_shapes.py` | Which prompts did a harness write rather than a person? |
| `scripts/mark_abstention.py`, `scripts/score_abstention.py` | Does a reading hold back when it should? |

## Collection cost

Run this before optimising a collector. The harness with the most history dominates the cost, and
that differs between machines.

```bash
python3 scripts/bench_collect.py --repeat 7
```

It prints a median and never makes an outbound request. `--profile` breaks one collection down by
function. `--simulate` measures a synthetic store instead of yours: pick a mix from
`--list-simulations`, or pass one such as `claude=12,codex=12`. Compare the sessions each collector
returned with the number asked for, because a generator that no longer matches a store collects nothing.

## Command coverage

Run `scripts/command_coverage.py` before changing what counts as a check. It reads the drift replay
corpus by default; `--dir ~/.claude/projects --days 30` reads your own sessions. It prints counts and
command names, never an argument or a line of output.

## Hook capture

`scripts/capture_hook.py --install` reads your `settings.json` and writes a merged copy,
`settings_with_hooks.json`, beside it. It overwrites nothing: read the copy, then swap it in
yourself. Your existing hooks keep working, and running it twice adds nothing.

Captures go to `~/.compass/captures`, and `--report` summarises them. Each line holds the event name,
the session prefix, a salted digest of the folder, the payload's top-level keys, the tool name and the
hook's own duration. It never holds a prompt, a tool argument, a tool result or a path.

## Launches and connections

`scripts/observe_journey.py run --mode MODE` starts this checkout's server under a recorder and
compares what it does with the tables in [SECURITY.md](../../SECURITY.md). `control` checks that the
recorder misses nothing on your machine. The server can make real model calls, so each run has a
Claude call budget and the recorder refuses any launch past it. The
[observer record](../design-owned-process-observer.md) covers its limits and budgets.

## Prompt shapes

`scripts/derive_prompt_shapes.py` recomputes the counts in the comment block of
`compass_runtime/harness_prompts.py`. Use `--claude-root` and `--codex-root` to point it at your own
stores. It reads every prompt, so it prints only counts and names from a fixed list, and raises an
error on anything else. It can't discover a new prose prefix, because that would mean printing prose.

## Abstention study

Marking and `--report` read local files and cost nothing. `--score` spends the operator's own Claude
allowance, so run `--report` first and `--score` on purpose. Neither script may run in CI. The
[study guide](../abstention/README.md) has the procedure, and
[the security page](../security/readings.md#the-abstention-check) has the spending limits and what
each file may hold.
