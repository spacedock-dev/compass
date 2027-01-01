# Working on the frontend

This guide covers the React page in `frontend/`. Read [CONTRIBUTING.md](../../CONTRIBUTING.md) first
for setup and pull request rules. Before changing anything a reader sees, read the
[Calm Compass record](../design-calm-compass.md) and use the words in its
[glossary](../design-calm-compass.md#glossary).

## Everyday commands

| Command | What it does |
|---|---|
| `pnpm dev` | Runs the page with live reload at `http://127.0.0.1:4581/` |
| `pnpm storybook` | Opens the component explorer at `http://127.0.0.1:6006/` |
| `pnpm lint`, `pnpm format` | Checks lint and formatting; rewrites formatting |
| `pnpm typecheck` | Checks types |
| `pnpm test` | Runs the unit, build and CSS tests |
| `pnpm build` | Writes the page that ships. Commit its output. |
| `pnpm build:check` | Checks that the committed page matches the sources |
| `pnpm exec playwright install chromium` | Installs the browser the stories use, once |

`pnpm dev` starts a Python server and a Vite server on port 4582. Type `r` to restart Python, then
reload the page. Ctrl+C stops both. It uses fixture data, with model calls, quota fetching and native
actions off. To see your own sessions, start `server.py` instead. If a port is taken, pass `--port`
and `--vite-port`; `--python` takes the absolute path of another interpreter, 3.12 or newer.

For a preview without Python, use `pnpm dev:preview` (port 4577), or `pnpm build:preview` and then
`pnpm preview` (port 4578).

Dependency install scripts are denied. To change the pnpm version, follow the
[pnpm procedure](../../AGENTS.md#quality-gate).

## Component stories

Storybook is where we verify the interface. When you change a component or view, update its story in
`frontend/stories/<component>.stories.tsx`, then run:

```bash
pnpm build:storybook
pnpm test:stories
```

A good story:

- Shows each variant, the disabled and pending states, and the changes a reader can trigger.
- Has a `play` function that finds things by role and accessible name, and asserts what the reader
  sees or what an action did, not a class name.
- Uses synthetic data only. [Calm Compass](../../frontend/stories/CalmCompass.stories.tsx) is the
  reference for approved pieces.

A new component in `frontend/src/ui` without a story fails a unit test. Stories also fail on a console
error, an external request or text with too little contrast: 4.5:1, or 3:1 for large text and glyphs.
Text over an image or gradient is counted as unmeasured, not passed. `Accessibility.stories.tsx`
checks narrow widths, zoom and Tab order.

To show a whole page, mount it over a scripted backend as `Drift.stories.tsx` does. A new reading
reason needs a fixture in `drift.reasons.ts` and its own story. Its test reads the reasons from
Python; set `COMPASS_TEST_PYTHON` if it can't find Python 3.12 or newer.

## Unit tests

- A `.ts` test runs under Node and a `.tsx` test in jsdom. A `.ts` test that needs a page starts with
  an `@vitest-environment jsdom` comment.
- Render the real component and click or type. Don't match strings in its source.
- `pnpm test:coverage` enforces the thresholds in `vitest.config.mts`. They only go up.
- Don't pass `--no-file-parallelism`. The jsdom tests need at least two workers.
- After changing a route's response, run `python3 scripts/regen_client_fixtures.py` and commit the
  result. `--check` reports stale fixtures.

### Recorded answers

`frontend/test/golden/` records what the retired page did. That page no longer exists, so never
regenerate or edit these files. If your change needs a different answer, edit the test that asks for
it and add an entry to [the migration record](../design-frontend-migration.md#held-to-recorded-answers).
A "no golden" failure means a step or input was renamed or added.

### Browser proofs

The older Playwright proofs (`pnpm test:*:browser`) are optional and CI doesn't run them. Use them for
what jsdom can't show: undo, IME composition, an open select list, layout and focus.
`pnpm test:production:browser` runs them against the built page, and `--shard a` or `--shard b` runs
half. Set `COMPASS_E2E_BUNDLE=production` to run one proof that way. CI does run `pnpm test:parser`
and `pnpm test:installed`, which check the shipped page and package.

## Rules for the page

- Anything a reader sets must survive a refresh. Keep it outside the node that shows it and add it to
  the [reader-state inventory](../design-reader-state.md).
- Draw data as React text. Never set `innerHTML`, because session titles come from files a project
  can write.
- Never sort rows on a value that ticks. Sort on state, then a fixed timestamp, then the session id.
- Every string, font and request stays local. The page loads nothing from another origin.
- Names such as `compass.next.*` and `data-next-*` are left from an earlier page. They don't mean
  there is a second frontend.

## Styles

- Edit the sheet of the surface you are changing, `frontend/src/<area>/<area>.css`. Tokens are in
  `frontend/src/styles/tailwind.css` and page chrome is in `shell.css`.
- Use one of the five type steps. Sentences use `--fs-body` and small labels use `--fs-label`. Nothing
  is smaller than 13px. Borders stay in px.
- Use an ink by its role: `--ink-label`, `--ink-value`, `--ink-absence` or `--ink-caption`.
- Recheck contrast when you change a token, because no test measures the palette itself. Text needs
  4.5:1 against `--bg`, `--panel` and `--sunk`, and selected must look different from unselected.
- Utilities always beat the `legacy` layer. Put surface chrome in variants or props, and layout in the
  surface's sheet.
- A pull request can't raise the CSS count. Lower the record when you delete rules, and check it with
  `pnpm test:styles --base origin/main`.
- A rule that no proof covers needs an entry with a reason in `frontend/css-coverage.json`. Check it
  with `pnpm test:css:coverage`.

The [stylesheet contract](../design-next-ui.md#nui-2-one-stylesheet-owns-the-interface) has the
reasons, and the [cleanup record](../design-shadcn-adoption.md#stylesheet-cleanup) covers the coverage
method.

## Updating frontend packages

This covers every package in the root `package.json` and what those packages pull in. Dependabot
proposes updates weekly, but it can't rebuild the page, so its pull requests stay red. Use one as the
list of what to update, do the steps below on your own branch, and add `Closes #N` for it.

1. Choose versions at least fourteen days old and write them into `package.json` exactly, with no
   range. Move families together: `vitest` with `@vitest/*`, `playwright` with `@playwright/test`,
   `storybook` with `@storybook/*`, `react` with `react-dom`. Give each major version its own pull
   request, and read its migration guide first.
2. Regenerate the lockfile. The setting is fourteen days in minutes, and pnpm refuses anything newer:

   ```bash
   pnpm install --lockfile-only --ignore-scripts --config.minimumReleaseAge=20160
   ```

   To move a package that only another package depends on, leave `package.json` alone and run:

   ```bash
   pnpm update <package> --depth Infinity --lockfile-only --no-save --ignore-scripts --config.minimumReleaseAge=20160
   ```

   Add an `overrides` entry in `pnpm-workspace.yaml` only when no release in the parent's range has
   the fix, with a comment saying when it can go. `pnpm why <package>` shows whether an existing entry
   is still needed.
3. Install from the new lockfile, then rebuild the page:

   ```bash
   pnpm install --frozen-lockfile --ignore-scripts
   pnpm exec playwright install chromium
   pnpm build
   git diff --stat
   ```

   A development tool should change only hashes in `react.integrity.json`. If `react.html` changed,
   say which package caused it. If the page fails its size check, find the package that grew it by
   building with only that one changed, then raise the bound and record why in the
   [sample session record](../design-sample-session.md#how-big-it-may-be).
4. Run `pnpm lint`, `pnpm typecheck`, `pnpm test`, `pnpm build:storybook`, `pnpm test:stories` and
   `pnpm audit`. If a new Biome reformats files, run `pnpm format` and build again.

Leave `frozenLockfile` out of `pnpm-workspace.yaml`, because it stops Dependabot from writing the
lockfile. If a week passes with no proposal, check the **Dependabot Updates** runs in the Actions tab.

## Adding a shadcn component

1. Preview it with `pnpm dlx shadcn@4.21.4 add button --dry-run`, then run it without `--dry-run`. Don't
   use `shadcn init`; it can't read this layout. Keep the CLI out of the dependencies.
2. Remove the registry's `cn` dependency and import from `@/lib/utils` instead. Pin Base UI to 1.8.0,
   and refuse any change to `minimumReleaseAgeExclude`.
3. Adjust the sizes and format the files, following the
   [adoption procedure](../design-shadcn-adoption.md#the-pull-request-procedure-for-a-component).
4. Start the file with a header naming the component, CLI version, registry URL and the SHA-256 of
   the fetched `content` before your edits. Say why you changed anything.
5. Add its story.

To update one, run the same command with `--dry-run --diff` and compare before applying. Keep our local
changes, and refresh the SHA-256 when you take new upstream content.

A new type step or radius must also be added to `extendTailwindMerge` in `frontend/src/lib/utils.ts`.

### Keeping reader state in shared components

| Component | Keep |
|---|---|
| Accordion, Collapsible | Controlled by the disclosure store, with `hiddenUntilFound`. Keep panels small, because closed content stays mounted. Re-apply a matching link target after mount. |
| Popover | The same store, non-modal, with initial and final focus off. Mount it inside `#app` through `container`. Escape closes all, and an outside click keeps the focus it chose. |
| Select | The value and its change handler stay with the caller. `displayGate` holds background updates only while the list is open. Escape closes the list first. |
| Input, Textarea | Uncontrolled. Pass the first words as `defaultValue`, don't size to content, and link a visible Label. |
| Card, Badge, Alert | Keep the original article, section and note elements. Static notes pass `announce={false}`. |
| ProjectTabs | Controlled by the route. Keep the labelled panel, focus keys and modified-key behavior. |
| Attention, Capacity | Each quota figure keeps its own clock. Consent stays in the page, and nothing is requested until the reader presses. |

The [adoption record](../design-shadcn-adoption.md) has the decision behind each row.
