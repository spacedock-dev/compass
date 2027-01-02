# Writing tests worth keeping

Read this before you add or change a test. A higher test count or coverage is no goal by itself.

## Before you add a test

Read the tests already in the area you are changing, then answer three questions in this order:

1. Can an existing test be refactored to include this check?
2. If not, can the tests around it be adjusted so that one of them covers it?
3. Does your change leave a test there to remove or adjust?

Add a new test when the first two answers are no. Say what you found in the pull request, briefly.

To see which tests already reach a line, run `python3 scripts/test_fitness.py measure --lines`,
then `python3 scripts/test_fitness.py reach FILE:LINE`. Treat the answer as a place to look.
Lines run in a child process, for a value an earlier test cached, or by a thread that outlives its test are not seen, so no test recorded on a line does not mean no test covers it.

A weekly workflow (`weekly-tests.yml`) keeps one GitHub issue, "Weekly test report", saying
what grew, what got slow and which planted mistakes no test caught. It holds each suite's
count to its areas' figures added up, and coverage to `scripts/fitness/ceilings.json`.
The repository's `test-fitness` skill acts on that issue: one draft pull request at a time.

## What stops a pull request

`scripts/test_guard.py` fails a pull request that adds a Python, Vitest or story test which:

- asserts nothing (a story with no `play` asserts nothing);
- only compares values written in the source, such as a constant with its value. Two values written
  out in the test, as in `assert True`, are refused whatever the test calls first;
- only checks that a mock was called, without what it was called with. Checking that nothing was
  called, or how many times, is let through.

It reads the source of the tests unittest lists and the Vitest files and stories, and follows helpers
in the test files and their support modules. It says "no assertion" only when it understands every
call in the test and its hooks: one it followed, or a plain one such as rendering, clicking, product
code or the standard library. Any other call lets the test through, so passing the check does not
make a test worth keeping. A skipped Vitest test is neither judged nor counted.

It also fails when an area holds more tests than the `tests` figure in `scripts/fitness/<area>.json`.
Merge, adjust or remove tests in that area, and it names the ones that look like yours. A budget is a
ceiling, not a goal. A big feature may raise it: change the figure and say why in one line under
`raised` in the same file. The check fails a test count that went up with no new reason. It also prints,
without failing, each raise with its reason, each area file that was removed or claims other modules,
and each figure that is above its area's count.

Tests that broke a pattern before the check are listed in `scripts/test_guard_exceptions.json` and
`frontend/build/test-exceptions.json`. Remove an entry once it no longer applies. `before_the_check`
only shrinks. If a test has to break a pattern, add it under `reasons` with one line saying why.

With `--base`, the figures and the lists are compared with the commit your branch started from. A
base that cannot be read stops the check; fetch it first.

CPU time needs a run, so no pull request is checked for it. The nightly run fails an area whose CPU
time passes its `cpu_seconds` figure, allowing for a slower machine, and fails when a Python test has
no recorded time. To see the same as a warning, run `python3 scripts/test_fitness.py measure`, then
`python3 scripts/test_guard.py time`.

## What a good test checks

- It checks what a reader gets: the words on screen, the published data, the request that was sent.
- It covers the absence too (nothing found, stale, unreadable, off), where Compass goes wrong most.
- It is named as a sentence about a person, such as
  `test_a_reader_can_retry_after_a_limit_saved_by_the_earlier_store`.
- Cases that differ only in their input go in one table, not one test each. In Vitest that is one
  `it` with `eachCase` from `frontend/test/cases.ts`, which names the failing row. `it.each` counts
  every row as a test.

## What not to write

- A constant compared with itself, or a function's output compared with the table it reads. Write the
  expected values out.
- A check that a mock was called, without what it was called with or what the reader then sees.
- A test that restates source text: a string matched in a source file, or a class name.
- A second copy of a check another test already makes.

Test a document only when it protects security or consent, or states a fact that must match the code,
such as a number, a setting's name or a path. Don't test how a sentence is phrased.

## Which level to use

| Level | Use it for | Where it lives |
|---|---|---|
| Unit | A rule with inputs and an answer, such as parsing or a threshold | `compass/skills/compass/tests/`, `scripts/tests/`, `frontend/src/**/*.test.ts` |
| Component | What a component does with a reader's action: what it calls, saves or requests | `frontend/src/**/*.test.tsx` |
| Story | What a reader sees on the page. A changed component or view updates its story, or adds one. | `frontend/stories/` |

Pick the lowest level that sees the behavior. Good examples are shortened real tests; bad ones are made up.

### Python unit test

```python
# Good: one table, and it fails if a limit leaks to another model or server.
def test_a_reader_does_not_share_a_limit_with_another_model_or_destination(self) -> None:
    self.report(200_000)
    for provider, model, destination in (
        ("claude", "claude-sonnet-5", "Anthropic"),
        ("claude", "claude-sonnet-5-5", "gateway.example"),
    ):
        with self.subTest(provider=provider, model=model, destination=destination):
            key = context_windows.route_key(provider, model, destination)
            self.assertIsNone(context_windows.lookup(self.config, key))


# Bad: both sides read the same constant, so a wrong value passes.
def test_default_limit(self) -> None:
    self.assertEqual(DEFAULT_LIMIT, limit_for("unknown-model"))
```

### Component test

```tsx
// Good: a held key is one action for the reader, so it saves once.
it('saves exactly once after an arrow key held across repeated keydowns is released', () => {
  const { save, thumb } = mount();
  for (let index = 0; index < 3; index += 1)
    fireEvent.keyDown(thumb, { key: 'ArrowRight', repeat: index > 0 });
  expect(save).not.toHaveBeenCalled();
  fireEvent.keyUp(thumb, { key: 'ArrowRight' });
  expect(save).toHaveBeenCalledExactlyOnceWith(3);
});

// Bad: "a mock was called" passes whatever was saved, and however many times.
it('saves', () => {
  const { save, thumb } = mount();
  fireEvent.keyDown(thumb, { key: 'ArrowRight' });
  fireEvent.keyUp(thumb, { key: 'ArrowRight' });
  expect(save).toHaveBeenCalled();
});
```

### Story

```tsx
// Good: it reads the words a screen reader announces.
export const OverTheLimit: Story = {
  args: { length: 2100 },
  play: async ({ canvasElement }) => {
    await expect(within(canvasElement).getByRole('status')).toHaveTextContent(
      '2100 characters; the limit is 2000.',
    );
  },
};

// Bad: it restates the source. A restyle breaks it, and a wrong sentence passes.
play: async ({ canvasElement }) => {
  await expect(canvasElement.querySelector('span')).toHaveClass('block');
},
```

## Waiting and timing

Don't wait on real time. A slow machine fails the test, and every run pays for the wait.

- Pass the clock in. In Python, take the time as an argument. In the frontend, use `createFakeClock`
  from `frontend/src/transport/testing.ts`.
- Wait for an event or a visible result, not for a fixed delay.
- To show that work stays small, count it (reads, calls or bytes) instead of timing it.
- A test that must measure real time is marked as [Flaky tests](../../AGENTS.md#flaky-tests) says.

### Checking that work stays linear

In the dashboard tests, `tests/steps.py` counts the work for you:

- `steps.linear` runs a call at a size and at twice that size, and fails when the steps grow by 2.2
  times or more, or by 1.5 for a case whose steps don't grow at all (`growth=steps.FLAT`). Its timed
  half, at a large size, runs only nightly. `once` reads a large input one time on every run, to check
  that a value in long text is still hidden.
- `steps.Scanned` is a string that also counts how far `find` reads, and `watch=` names modules whose
  regular expressions are measured by how far each search is asked to look.
- `steps.sample` runs a few cases of a randomized comparison on each change and all of them nightly.

Nightly means GitHub's scheduled run. Set `COMPASS_TIMED_TESTS=1` to run the same thing yourself.

A step count does not see work done inside C: backtracking in one regular expression match, a
`str.find`, a slice or another copy. The two helpers above cover how far a search is asked to look.
Only the nightly timed half sees the rest.

Before you shrink an input or a sample, plant the mistake the test guards against and check that the
small version still fails.

## Tests over two seconds

A dashboard test on a pull request should use under two seconds of CPU time. These modules hold
tests that still use more. `python3 scripts/test_fitness.py slow` prints the current list from a
measurement, so run `python3 scripts/test_fitness.py measure --suite dashboard` first.

| Modules (`test_` left off) | Why they are still slow |
|---|---|
| `reading_long_reconcile`, `reading_long_worker`, `reading_native`, `reading_partial_publication`, `reading_source_admission`, `reading_source_collect`, `reading_useful_long` | They run a check at the real size limits: records of several megabytes, sent in 512 KiB parts. |
| `check_line_parser`, `header_redaction`, `history`, `nested_logins`, `pasted_credentials`, `records`, `redaction_canary`, `redaction_compositions`, `redaction_corpus` | Each tries many spellings of a hidden value on every surface. A smaller set would check less masking. |
| `filter_chains`, `git_status`, `launch_and_send_pins`, `security_primitives` | They read the whole source tree. |
| `frontend_quality_gate`, `quality_gate` | They run the gate's own script, which reads every test to decide what a change needs. |
| `analysis_result`, `codex_holds`, `http_admission_matrix`, `live_lease` | They drive a local server, or spend a real limit to its end. |
| `plan_links`, `session_outline`, `summary_store` | They fill a store or a record to its real bound, or start Git. |

## Break the code to see the test fail

Before you keep a test, break the behavior it guards (change a `<` to `<=`, or delete the line) and
watch it fail. Put the code back from a saved copy, because `git checkout --` also discards your other
uncommitted work. If the test still passes, fix the test. Often `assertIn(word, text)` matched part
of a longer word, or the test built both sides of the comparison from the same data.

When you join, shrink or remove a test, do this for each check it made, on `main` and on your branch.
When a test patches a limit, a wait or a size to something small, keep one test at the real value:
one input just inside it and one just past it. For a wait, pass in the clock. Otherwise nothing fails
when the real value changes.
