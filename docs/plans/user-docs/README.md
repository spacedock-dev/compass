# User docs restructure plan

Transient plan for unshipped work. Delete it once the last pull request in
[Sequencing](#sequencing) has landed, after folding anything durable into the owning doc.

This file lives under `docs/plans/`, a named development area, so internal provenance may stay. It is
written for a contributor who was not part of the 2026-12-16 review.

## Diagnosis

Three independent reviewers read the user-facing docs on 2026-12-16: a new user, a daily user, and a
contrarian who critiqued the first proposal. Each blocking claim was re-checked against the tree.
Their shared finding is that the docs are organised by artifact rather than by reader task, and that
they regrow because nothing budgets their length.

Line counts at `0fae2563e` (the base of this plan; `main` at the time of writing):

| File | 2026-10-01 | `0fae2563e` |
|---|---|---|
| `SECURITY.md` | 2,928 | 7,602 |
| `HOW_TO_USE.md` | 573 | 1,346 |

`SECURITY.md` went through 324 commits in that window. The review's own measurement at `400825d02`
was 7,584 and 1,346 lines, so `SECURITY.md` has grown another 18 lines since. The drift is accretion: each feature adds a paragraph that was true when written, and a
staleness diff does not catch a page that is accurate and four times too long.

## Owner rulings

The owner chose each answer below on 2026-12-16 from options the burndown coordinator proposed,
informed by the inventory on #1577.

### README front matter (#1578)

1. **Accuracy sentence: "Lower in the README".** It moves from the lede to the README's limits or
   progress-check part. The test needs the sentence word for word in `README.md` and the board's
   how-to popup, not at a particular place, so it still passes, and the lede can say what Compass is.
2. **'Upgrading from before 2.0' block: "One line + link".** One line in the README's upgrade note
   says a pre-2.0 unasked-readings flag now also covers Claude Code, with a link to
   `docs/security/readings.md#unasked-readings`. The consent fact stays on the front door, in short form.
3. **Telemetry paragraph: "One line + link".** Keep the "Six kinds of traffic can leave your machine"
   sentence under `## 3. How it works` (a test pins it there) with a link to
   `how-it-works#what-can-leave-your-machine`; drop the vendor details from the README.
4. **Section 4, Validation: "Move to CONTRIBUTING".** The README keeps one line pointing contributors
   to `CONTRIBUTING.md`.
5. **What changed for upgraders: "Link GitHub Releases".** One line in the README links the Releases
   page.

### Feature ownership (#1579)

1. **Who owns a feature for a human reader: "Reference owns facts".** The shipped `reference/*.md`
   file owns what a feature is and its limits; a `docs/how-to` guide owns how to set it up;
   `docs/how-it-works.md` stays the tour and links both. No new folder, and the existing vocabulary
   guards keep covering the owners.
2. **SKILL.md links: "References only".** Human pages link `reference/*.md`, never `SKILL.md`.
3. **Design-record links: "Background only".** Allowed only as a closing "why it works this way" link,
   never as the only place a fact the reader needs lives. Facts a reader needs move into the user
   page.
4. **The glossary readers are sent to: "dashboard.md words table".** The "Words on the board" table in
   `reference/dashboard.md`, with its Earlier wording column, is the reader-facing glossary. User
   pages link it.
5. **`docs/how-to/05-plan-board.md`: "Rename with a redirect".** It is renamed with the other guides,
   and a short file stays at the old path pointing to the new one, so boards already installed still
   land somewhere.

The 18 duplication rows the inventory marked for #1579 stay as they are unless a later pull request
moves a sentence, and that pull request updates the test with it.

**The per-feature table is not a ruling.** The comment on #1579 gave this table as the coordinator's
reading of ruling 1. This plan proposes it, and the owner can correct it here or on the issue. The
exact guide filenames are settled by #1596.

| Feature | Owns what it is and its limits | Owns how to set it up |
|---|---|---|
| Sessions and states | `reference/dashboard.md` | — |
| Needs you and notifications | `reference/notifications.md` | `docs/how-to` notifications guide |
| Goals and progress checks | `reference/intent-and-drift.md` | `docs/how-to` progress-check guide |
| Summaries | `reference/intent-and-drift.md` | `docs/how-to` progress-check guide |
| Work map | `reference/dashboard.md` (Work map) | the Work map setup guide |
| AI allowance | `reference/options.md` | `docs/how-to` guide for the allowance |
| Terminal and status line | `HOW_TO_USE_TERMINAL.md` | `docs/how-to` status-line guide |
| Paseo | `docs/how-to` Paseo guide | `docs/how-to` Paseo guide |

### The SECURITY.md split (#1603)

1. **What stays and what moves: "docs/security/ folder".** `SECURITY.md` keeps the invariants, the
   accepted exposures, the outbound summary and how to report a vulnerability. Per-feature ledger
   sections move whole into user-facing `docs/security/<area>.md` files, under the same
   public-documentation rules, with every old anchor still resolving. Study ledgers move to
   `docs/abstention/`.
2. **Size budget: "The post-split size".** `SECURITY.md`'s ceiling under #1581 is set at whatever the
   split leaves, and only ratchets down after that, like the other docs.

The split lands after the guides and lookups work, in one pull request with full adversarial review.
That review starts from an inventory of the inbound anchors and the runtime and test citations for
each section, and a script-produced map from each old anchor to its new target.

## Inventory

#1577 searched every Python test under `compass/skills/compass/tests/` and `scripts/tests/`, the
validator, `scripts/ci_scope.py`, `frontend/src`, `frontend/test`, `frontend/build`, the runtime and
the shipped skill's links at `0fae2563e`. The full tables are in
[the #1577 comment](https://github.com/spacedock-dev/compass/issues/1577#issuecomment-7756348402);
they run to about 60K and are not copied here.

- `test_documentation.py` holds 175 test methods in 31 classes; about 140 read a user-facing page
  (a hand count). Table 1 has 152 rows covering those and 18 tests in other files.
- 20 rows are duplication, where CI fails unless the same text sits in each named place: 2 for #1578
  (the README outbound-traffic count and the Claude reader limit sentence) and 18 for #1579.
- About 90 tests read `SECURITY.md` by literal path and find a section by exact heading text. They
  need no duplication, but the split breaks all of them until their paths are edited.
- Table 2 lists pins outside tests: the runtime's heading citations into `SECURITY.md`, the derived
  deny list in `scripts/ci_scope.py` (169 paths), the Work map setup prompt in
  `frontend/src/plan/setupPrompt.ts`, `ROOT_DOCS`, the README install strings, the promise-map parity
  check, the banned `localhost` spelling, the 24,000-byte `SKILL.md` limit and about 60 anchored
  `HOW_TO_USE.md` links.
- `frontend/src/drift/sentences.ts` links `docs/security/readings.md#claude-code-reading-calls` and nothing checks
  it; `docCitations.test.ts` only matches `docs/…` links.

"Moves that need a re-ruling first" in the comment is grouped by issue. Two of its groups bear on
sequencing:

- **The `HOW_TO_USE.md` move.** `test_how_to_use_snippets.py` opens the file by path and needs its
  fenced snippets and the "Nest a launched run under its coordinator" section to stay together.
  `FooterDocumentationTest` and `test_documentation.py` pin several headings. `ROOT_DOCS` and
  `ci_scope.PROSE` list the file, `reference/notifications.md` links it by absolute URL, and its
  vocabulary and retired-claim guard lists do not cover `docs/how-to/*`, so those lists must grow
  with the move.
- **The `SECURITY.md` split.** The tests need the headings listed in the comment; the runtime cites
  four of them; `TheLaunchAndSendTableNamesRealTestsTest` needs one table in one section with 16
  named rows and 17 switches.

## Sequencing

One pull request per conflict surface, in this landing order. `docs/plans/` is touched only by this
pull request and the closing one, and `COMPATIBILITY.md`'s `docs-synced-through` marker is
stamped once, by the closing pull request, because a parallel `sync-docs` pass cannot vouch for a
sibling's work it never read.

1. **Guardrails with corrections (stacked).** The size ceilings the validator enforces on the
   user-facing docs and the test that holds the shipped options table equal to `MANUAL.md` (#1581,
   #1583), with the factual corrections (#1584 to #1592) stacked on top because they edit the same
   files and must land under the new ceilings.
2. **This plan.** The plan, the `AGENTS.md` documentation table, the `sync-docs` map and its prune step.
3. **Front door.** An install table that ends at an open board (#1593), one quick start and one
   docs map applying #1578's five rulings (#1594), and how-it-works kept a tour of the board (#1595).
4. **The `HOW_TO_USE.md` move, in a quiet window.** Sections move into `docs/how-to/`, the
   `05-plan-board.md` rename with its redirect included. Quiet means no sibling is editing
   `HOW_TO_USE.md` or the tests that pin its headings.
5. **Lookups.** One harness matrix with the reader routing (#1599, #1586), one troubleshooting guide
   (#1598), one table of what each model call sends with `MANUAL.md` rows cut to what an option does
   (#1600, #1601), and a summary and contents list at the top of `SECURITY.md` (#1602).
6. **The `SECURITY.md` split, last.** One pull request, full adversarial review, anchor map as above.
7. **Help links, the cold reader, then the closing stamp.** The board's Help links to the guides
   (#1604); a reader new to Compass installs it from the README alone and runs a first check (#1605,
   on a throwaway session with synthetic content, notes redacted); and the pull request that deletes
   this plan and stamps `docs-synced-through` once, from `main`, naming what the range covers (#1606).

## Considered and dropped

- A `docs/features/` folder. Reference files already own what a feature is.
- A third glossary. The "Words on the board" table is the reader-facing one, and the Calm Compass
  glossary stays the design record.
- A separate privacy page. `how-it-works#what-can-leave-your-machine` already is one.
- A repository "What's new" page. GitHub Releases carry it, and the README links them.
- `<details>` blocks around limits, consent or what is sent. Those must stay on the page.
- Renaming `05-plan-board.md`. The review listed this as dropped; **the owner ruled otherwise on
  2026-12-16** (feature ownership ruling 5): it is renamed, with a redirect left at the old path.
