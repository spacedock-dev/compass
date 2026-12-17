# Understand each issue in the group

## Prerequisites

Before the first group: `gh stack --version` is 0.3.0 or later, the same in every worktree, and
browser automation is available for the walks. When a capability an operation needs is missing,
stop before that operation; a walk that cannot run is reported by name, never skipped silently.

## Deep dive

Set `run_state.py set <run-dir> groups.<g>.stage UNDERSTAND`. Run the adapter's **Understand**
section at the plan stage's model, as soon as scope is known, so the builder starts from it. Write the analysis to `<run-dir>/out/analysis-<issue>.md`: current
behaviour, the gap, files and contracts, blockers and a concrete approach. Skip any interview,
branch or plan-file hand-off a supporting skill offers. An unresolved architectural choice becomes
a decision issue.

Mark work started with the adapter's lifecycle rule, and read the contract notes that name the
issue, its container's maintained notes, and any ruling it cites (`DEC-*` in
`docs/design-reading-a-session.md`, `NUI-*` in `docs/design-next-ui.md`).

## Walk before building

Invoke `visual-review-and-fix` in `Mode 1: before development` for every issue; its calibration
table sets the depth. The coordinator walks, delegated groups too, because only it has the browser.
The acceptance criteria come out of the walk, not the issue text. File what predates the issue. If
the walk contradicts the issue's plan, correct the issue first; approval covers that write.

Draft a missing User value brief first: two sentences, who notices and when, with the promise and
move from [development tracking](../../../../docs/development-tracking.md#how-work-links-to-a-promise).
At least one criterion is a property a user can see, with its own `Verified by:` clause; when the
move is `none`, the brief says why no user sees the change. Public GitHub issues use public promise
wording.

## Design reference

Only for an issue with a `## Design reference` section. Its `### Prompt to use` fence is an
instruction and part of the plan.

- Read the files the section names before any markup and before the Mode 1 walk. Run its dated
  staleness check rather than trusting the paths.
- Hand the fenced prompt verbatim to whoever writes the code, yourself included.
- The section's own precedence rule governs. Do not invent one.
- A difference between today's surface and the design is the work, not a defect to file; tell
  Mode 1 so. Something the design does not address is still a defect.
- A design defect the issue does not take up is filed. An issue with no reference has none: never
  borrow a sibling's. A section missing its file list, precedence rule or staleness check is
  incomplete: name the gap and hand it back.
- A refused design read after approval is a stop.
- `visual-review-and-fix` is never handed the reference: carry the design's copy and states into the
  Mode 2 walk yourself. A string the design specifies and the build paraphrases is a finding.

## Issues with no build

- **Decision issue.** Make the question answerable, recommend one answer, and stop for the ruling
  for that issue and its dependents only. It closes when the ruling is written into the documents its
  criteria name; that docs change is its layer. When the owner delegates the choice, record their
  words with the ruling. Record the ruling with `run_state.py ruling <run-dir> "<text>" --issue <issue>`.
- **Research issue** (it finds something out and names no change). Dispatch the research at the build
  stage's setting, verify its main claim yourself, and close it on a findings comment whose receipt
  says there was no PR. File what the findings call for as new issues.

Then `run_state.py set <run-dir> groups.<g>.stage BUILD`.
