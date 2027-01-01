# Working on the frontend

This guide covers the React page in `frontend/`. Read [CONTRIBUTING.md](../../CONTRIBUTING.md) first
for setup and pull request rules. Before changing anything a reader sees, read the
[Calm Compass record](../design-calm-compass.md) and use the words in its
[glossary](../design-calm-compass.md#glossary).

## Everyday commands

| Command | What it does |
|---|---|
| `pnpm dev` | Runs the page with live reload at `http://127.0.0.1:4581/` |
| `pnpm storybook` | Serves the component explorer at `http://127.0.0.1:6006/` |
| `pnpm lint`, `pnpm format` | Checks lint and formatting; rewrites formatting |
| `pnpm typecheck` | Checks types |
| `pnpm test` | Runs the unit and build tests |
| `pnpm test:styles --base upstream/main` | Checks that hand-written CSS did not grow |
| `pnpm build` | Writes the page that ships. Commit what it changes. |
| `pnpm build:check` | Checks that the committed page matches the sources |
| `pnpm exec playwright install chromium` | Installs the browser the stories use, once |

`pnpm dev` starts Python on port 4581 and Vite on port 4582. Open the Python one. Type `r` and press
Enter to restart Python, then reload the page. Ctrl+C stops both. It uses fixture data, with model
calls, quota fetching and native actions off. To see your own sessions, start `server.py` instead.
If a port is taken, pass a different `--port` for Python or `--vite-port` for Vite. `--python` takes
the absolute path of another interpreter, 3.12 or newer.

For a preview without Python, use `pnpm dev:preview` (port 4577), or `pnpm build:preview` and then
`pnpm preview` (port 4578).

Dependency install scripts are denied. To change the pnpm version, follow the
[pnpm procedure](../../AGENTS.md#quality-gate).

## Component stories

Storybook is where we verify the interface. When you change a component or view, update its story in
`frontend/stories/<component>.stories.tsx`, then run:

```bash
pnpm exec playwright install chromium   # once
pnpm build:storybook
pnpm test:stories
```

A good story:

- Shows each variant, the disabled and pending states, and the changes a reader can trigger.
- Has a `play` function that finds things by role and accessible name. [Writing tests worth
  keeping](testing.md) says what it should assert, and when a story is the right level.
- Uses synthetic data only. [Calm Compass](../../frontend/stories/CalmCompass.stories.tsx) is the
  reference for approved pieces.

Stories that differ only in their input are one story: loop over the cases under `step`. For
whole-page states that need their own render, [`inTurn`](../../frontend/stories/inTurn.tsx) shows
them one at a time, checks each one and leaves a button per state for a person looking. Join only
states of the same behavior.

A new component in `frontend/src/ui` without a story fails a unit test. Stories also fail on a
console error, an external request or text with too little contrast: 4.5:1, or 3:1 for large text
and glyphs. Text over an image or gradient can't be measured, so it fails too unless it has a
reviewed exception. `Accessibility.stories.tsx` checks narrow widths, zoom and Tab order.

To show a whole page, mount it over a scripted backend as `Drift.stories.tsx` does. A new reading
reason needs a fixture in `drift.reasons.ts` and its own story. Its test reads the reasons from
Python; set `COMPASS_TEST_PYTHON` if it can't find Python 3.12 or newer.

## Unit tests

- A `.ts` test runs under Node and a `.tsx` test in jsdom. A `.ts` test that needs a page starts with
  an `@vitest-environment jsdom` comment.
- Render the real component and click or type. [Writing tests worth keeping](testing.md) covers what
  to check, and what not to write.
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

The older Playwright proofs (`pnpm test:*:browser`) are optional and CI doesn't run them. Use them
for what jsdom can't show: undo, IME composition, an open select list, layout and focus. `pnpm
test:production:browser` runs them against the built page, and `--shard a` or `--shard b` runs one
of two groups. Set `COMPASS_E2E_BUNDLE=production` to run one proof that way. CI does run `pnpm
test:parser` and `pnpm test:installed`, which check the shipped page and package.

## Rules for the page

- When a reader sets something, such as an open panel or a draft, a refresh must not lose it. Keep it
  outside the node that shows it, and add it to the [reader-state inventory](../design-reader-state.md),
  which also lists what Compass leaves to the browser.
- Draw data as React text. Never set `innerHTML`, because session titles come from files a project
  can write.
- Never sort rows on a value that ticks. Sort on state, then a fixed timestamp, then the session id.
- Load nothing from another origin. Fonts and other assets ship inside the page.
- Names such as `compass.next.*` and `data-next-*` are left from an earlier page. They don't mean
  there is a second frontend.

## Styles

- Edit the sheet of the surface you are changing, `frontend/src/<area>/<area>.css`. Tokens are in
  `frontend/src/styles/tailwind.css` and page chrome is in `shell.css`.
- Use one of the five type steps. Sentences use `--fs-body` and small labels use `--fs-label`. The
  smallest is 0.8125rem, which is 13px by default. Borders stay in px.
- Use an ink by its role: `--ink-label`, `--ink-value`, `--ink-absence` or `--ink-caption`.
- Recheck text contrast when you change a token, because no test measures every ink. Text needs
  4.5:1 against `--bg`, `--panel` and `--sunk`, and selected must look different from unselected.
- Utilities beat ordinary rules in the `legacy` layer, whatever their specificity. Put surface
  chrome in variants or props, and layout in the surface's sheet.
- Hand-written CSS can't grow. `frontend/css-budget.json` records its size in bytes, so lower that
  number when you delete rules. Check it with `pnpm test:styles --base upstream/main`.
- A rule the browser proofs never used, or one repeated in two sheets, needs an entry in
  `frontend/css-coverage.json` with a reason. Check it with `pnpm test:css:coverage`.

The [stylesheet contract](../design-next-ui.md#nui-2-one-stylesheet-owns-the-interface) has the
reasons, and the [cleanup record](../design-shadcn-adoption.md#stylesheet-cleanup) covers the coverage
method.

## Updating frontend packages

This covers every package in the root `package.json` and what those packages pull in. Dependabot
proposes updates weekly, but it can't rebuild the page, so its pull requests stay red. Use one as the
list of what to update, do the steps below on your own branch, and link the bot's pull request in yours.

1. Choose versions at least fourteen days old and write them into `package.json` exactly, with no
   range. Move families together: `vitest` with `@vitest/*`, `playwright` with `@playwright/test`,
   `storybook` with `@storybook/*`, `react` with `react-dom`. Give each major version its own pull
   request, and read its migration guide first.
2. Regenerate the lockfile. The setting is fourteen days in minutes. Check that pnpm
   did not add a `minimumReleaseAgeExclude` entry, which would switch the delay off for a package:

   ```bash
   pnpm install --lockfile-only --ignore-scripts --config.minimumReleaseAge=20160
   ```

   To move a package that only another package depends on, leave `package.json` alone and stay within
   its parent's range. Replace `PACKAGE` with its name:

   ```bash
   pnpm update PACKAGE --depth Infinity --lockfile-only --no-save --ignore-scripts --config.minimumReleaseAge=20160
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
2. Remove the registry's `cn` dependency and import from `@/lib/utils` instead. Keep the
   Base UI version already in `package.json`, and don't add a `minimumReleaseAgeExclude` entry.
3. Adjust the sizes and format the files, following the [adoption
   procedure](../design-shadcn-adoption.md#the-pull-request-procedure-for-a-component).
4. Start the file with a header naming the component, CLI version, registry URL and the SHA-256 of
   the fetched `content` before your edits. Say why you changed anything.
5. Add its story.

To update one, run the same command with `--dry-run --diff` and compare before applying. Keep our local
changes, and refresh the SHA-256 when you take new upstream content.

A new type step or radius must also be added to `extendTailwindMerge` in `frontend/src/lib/utils.ts`.

### Keeping reader state in shared components

These components hold something the reader set, such as an open panel or typed words. Keep that
behavior when you change one.

Accordion and Collapsible:

- The disclosure store controls them, with `hiddenUntilFound` on so browser search can find closed text.
- Closed content stays mounted, so keep panels small.
- After mounting, apply a link target that points inside a panel again.

Popover:

- The same store controls it. It is not modal, and it doesn't move focus when it opens or closes.
- Mount it inside `#app` with the `container` prop.
- Escape closes every open popover. After an outside click, focus stays where the reader clicked.

Select:

- The caller owns the value and the change handler.
- `displayGate` holds background updates while the list is open, so the choice doesn't move.
- Escape closes the list before it does anything else.

Input and Textarea:

- Leave them uncontrolled, and pass the first words as `defaultValue`.
- Don't size them to their content. The reader's own dragged height is restored.
- Link each one to a visible Label.

Card, Badge, Alert and ProjectTabs:

- Keep the original article, section and note elements.
- Pass `announce={false}` to an Alert that should not be read aloud. It also removes the role.
- The route controls ProjectTabs. Keep its labelled panel, focus keys and modified-key behavior.

Attention and Capacity:

- Each quota figure keeps its own clock, and consent stays in the page.
- Quota reading is on until the reader turns it off. A model request needs the reader to press first.

The [adoption record](../design-shadcn-adoption.md) has the decision behind each row.
