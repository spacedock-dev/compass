# Adding a harness

A harness is a coding agent Compass can show, such as Codex or Goose. Read
[CONTRIBUTING.md](../../CONTRIBUTING.md) first for setup and pull request rules.

Before writing code, decide whether it needs its own row. Two store formats can be one harness, and
one vendor can have two harnesses. The [registry record](../design-harness-registry.md) explains how
to tell.

## Steps

1. Add a collector module under `compass/skills/compass/compass_runtime/collectors/`. Follow
   `codex.py` for the shape. Use `droid.py` as the template for JSONL stores and `goose.py` for SQLite.
2. Add a row to `default_harnesses()` in `compass_runtime/harness_registry.py`. `HarnessSpec` there
   is the contract: a key, a label, a discovery check that takes `(config, state)`, and a collector
   that takes `(config, state, now, window_hours, show_all)`.
3. Add a fixture builder to `tests/test_reader_kit.py`, whose docstring holds the contract. The
   suite fails for a harness without one. Its shared cases cover a missing, empty, unreadable,
   cut-off, mistyped or newer store, a key in a title or prompt, and the age window.
4. Add tests with a synthetic store, including a path with glob metacharacters, `%`, `#`, spaces
   and non-ASCII characters.
5. Add its key and label to `frontend/src/help/agents.ts` and to the list in `Help.test.ts` beside it,
   then run `pnpm build`. Other parts of the page read names from the server.
6. Describe the data source and its limits in the [dashboard
   reference](../../compass/skills/compass/reference/dashboard.md#about-compass). A test checks that
   the paths you list are ones Compass searches.
7. Add the new module to `COMPASS_RUNTIME_FILES` in `scripts/validate_plugins.py`.
8. Name it in the `description` of all five plugin manifests, in `longDescription` in
   `compass/.codex-plugin/plugin.json`, and in `DESCRIPTION` in `compass_runtime/cli.py`. A test
   compares each list with the registry.

## Rules for a collector

- Keep discovery cheap: an `isdir`, or `any_store_dir()`, `any_glob_under()` or
  `any_glob_stores()`. It answers yes or no, so it must not build a list of matches.
- Find stores through the candidate-set resolver, not one hardcoded path. Honor the harness's
  documented relocation variable if it has one.
- Carry on when the store's format changes. One bad record must not take a collector offline.
- Fill in the fields of `base_session` in `compass_runtime/sessions.py` that your store can answer,
  and leave the other defaults alone. Don't add a field only your harness sets. Set `provider` only
  if the harness spends another product's allowance, as Pi and OMP do.

The [server guide](server.md#rules-for-reading-files) has the rules for reading files safely.

## Adding a quota source

A harness can also publish quota through the optional `usage` provider on `HarnessSpec`. The vendor
decides which shape applies:

| Where the quota comes from | Examples |
|---|---|
| The harness's own store | Codex, Copilot |
| A fetch with the harness's own credential | Claude, Cursor |
| A command the harness pushes its quota to | Antigravity |

A fetch also sets `usage_is_fetch`, which shows the disclosure, and needs a row in `FETCH_VENDORS` in
`quota.py`. The disclosure names each login it uses, so update its words in
`frontend/src/capacity/UsageConsent.tsx`.

Two things are required:

- Name the endpoint and where the credential lives in [Usage quota
  reads](../security/outbound-lookups.md#usage-quota-reads-the-quota-fetcher), in the same pull
  request as the code.
- Capture a real payload from a live install before you write the parser. Vendor docs have been
  wrong about a field name, a unit or a rendering for every source so far, and the failures were
  silent, such as cents read as dollars.

The [usage quota record](../design-usage-quota.md) lists those cases and the approaches that were
rejected.
