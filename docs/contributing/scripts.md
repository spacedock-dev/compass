# Measurement scripts

These scripts are for measuring and researching Compass. You don't need them for an ordinary
change, and CI only runs their tests, never a live measurement. Run them from the repository root.

| Script | Answers |
|---|---|
| `scripts/bench_collect.py` | What does reading sessions cost, in total and per harness? |
| `scripts/command_coverage.py` | Which commands do sessions run as checks, and which does Compass miss? |
| `scripts/capture_hook.py` | What does a harness lifecycle event mean, and when does it arrive? |
| `scripts/observe_journey.py` | What does a Compass server launch and connect to? |
| `scripts/derive_prompt_shapes.py` | Which prompts did a harness write rather than a person? |
| `scripts/mark_abstention.py`, `scripts/score_abstention.py` | Does a reading hold back when it should? |
| `scripts/test_fitness.py` | How many tests does each area have, how long do they take and what do they reach? |
| `scripts/seeded_faults.py` | Do the tests fail when a known mistake is planted? |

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

Run `scripts/command_coverage.py` before changing what counts as a check. This reads
your Claude Code sessions changed in the last 30 days:

```bash
python3 scripts/command_coverage.py --dir ~/.claude/projects --days 30
```

It prints counts and command names, never an argument or a line of output.

## Hook capture

`scripts/capture_hook.py --install` reads your `settings.json` and writes a merged copy,
`settings_with_hooks.json`, beside it. It never changes `settings.json`, but it replaces an earlier
merged copy. Read the copy, then swap it in yourself. Your existing hooks keep working, and running
it twice adds nothing.

Captures go to `~/.compass/captures`, or to `COMPASS_CAPTURE_DIR` if you set it, and `--report`
summarises them. Each line holds the event name, the session prefix, a salted digest of the folder,
the payload's top-level keys, the tool name and the hook's own duration. It never holds a prompt, a
tool argument, a tool result or a path.

## Launches and connections

`scripts/observe_journey.py run --mode no-model` starts this checkout's server under a recorder and
compares what it does with the tables in [SECURITY.md](../../SECURITY.md). `control` tests the
recorder on your machine against launches and connections it already knows. Other modes can make real
model calls, so each has a Claude call budget and the recorder refuses any launch past it. The
[observer record](../design-owned-process-observer.md) covers its limits and budgets.

## Prompt shapes

`scripts/derive_prompt_shapes.py` recomputes the counts in the comment block of
`compass_runtime/harness_prompts.py`. Use `--claude-root` and `--codex-root` to point it at your own
stores. It reads every prompt, so it prints only counts, short tag names and labels already in the
source, and raises an error on anything else. It can't discover a new prose prefix, because that
would mean printing prose.

## Test fitness

```bash
python3 scripts/test_fitness.py measure --lines
python3 scripts/test_fitness.py report
```

`measure` runs the suites and writes what it saw under `.test-fitness/`, which Git ignores. Limit it
with `--suite`. Take coverage in a run of its own, with `--coverage`: some tests skip themselves
under coverage, so a map taken with it would miss them. A new measurement drops lines and coverage
taken from other source.

Then `report` prints each area, `slow` lists the tests over two seconds of CPU, `reach` takes a
source file or a test and names the tests that run the same lines, and `compare` sets two measured
folders side by side. Those four take `--json`. `reach` refuses a file that has changed since it was
measured.

`shard-costs` turns the measured times into `scripts/shard_costs.json`, which balances the CI
shards; [AGENTS.md](../../AGENTS.md#shard-balance) says how to refresh it.

A skipped, failed or unrecorded test is listed apart and never counted as reaching nothing. Lines
run in `setUpClass` or `setUpModule` count for the tests of that class or module, and lines that run
when a module loads count for no test. Two tests that reach the same lines may still check different
inputs, so treat that as a place to look and not as proof of a repeat. Lines run in a child process, for a value an earlier test cached, or by a thread that outlives its test are not seen, so no test recorded on a line does not mean no test covers it.

For a frontend file, `reach` names the tests and stories that import it, because Vitest and Storybook
record no lines per test. The `*.test.mjs` files are in no area and are not measured.

An area is one file under `scripts/fitness/`, holding its test modules and its baseline. A new test
module goes in exactly one of them, or the command stops and names it. `baseline` records the last
measurement there.

## Seeded faults

```bash
python3 scripts/seeded_faults.py --area redaction
```

Each area's list is in `scripts/faults/`. The run plants one mistake at a time in a copy of the tree,
never in your checkout, and runs the tests named for it. It exits 1 unless every fault is caught or
has a `note` saying why not.

A catch means a test body failed twice with the fault and passed twice without it. Anything less is
named: `missed`, `missing` (no test ran), `unclean` (fails without the fault, or only sometimes),
`broken` (the planted text stopped the code loading, or no test body ran) and `timeout` (a time
limit, which a busy machine can hit with correct code). Each catch prints the failing test and its
error. A fault whose text no longer matches the source exits 2 and is named: update the entry with
the code you changed.

Before you delete or merge tests, run their area. Don't add a fault that can loop or grow without
bound, because the time limit doesn't stop memory use.

## Abstention study

`scripts/score_abstention.py --report` costs nothing, so run it first. Live scoring (`--score` with
a `--producer`) spends your own allowance with that vendor and needs the owner's authorization.
Never run it in CI. The [study guide](../abstention/README.md) has the procedure, and [the security
page](../security/readings.md#the-abstention-check) has the spending limits and what each file may
hold.
