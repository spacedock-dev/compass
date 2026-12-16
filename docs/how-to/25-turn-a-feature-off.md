# Turn a feature off

## Before you start

- Set `SKILL` to your Compass skill directory, as [Find the copy your commands will run](01-find-your-launcher.md) shows.

Each flag belongs to the dashboard process, so changing one means restarting.

| Flag | What stops |
|---|---|
| `--no-ask` | The ask lane, in both directions. See [the off switch](04-let-a-session-ask-you.md#the-off-switch) |
| `--no-usage` | Credential-backed quota fetching. Disk-read quota evidence remains |
| `--no-dismiss` | Marking a session handled, and the store that remembers it |
| `--no-events` | The event coordinator. State comes from scanning stores rather than from pushed events, and the session-end store is neither read nor written |
| `--no-spacedock` | Reading Spacedock workflow state out of a project; saved stage conditions remain readable but suspended |
| `--no-tripwires` | Workflow stage conditions and every read or write of their saved store |
| `--no-git` | The end-of-session git probe, project check-script reads, Work map reads from Git and the branch reads that match sessions to tracker items |
| `--no-plan` | Reading Work map settings and sources, and capturing working folders for Work map. `/api/plan` answers 404 |
| `--no-plan-trackers` | Tracker CLI reads for Work map, including the reads that supply tracker asks. Work map can still read local files |
| `--no-ci-read` | Reading a pull request's or merge request's CI checks from GitHub or GitLab when you press Check progress. Read pull request status in Settings is held off. Tracker reads for Work map have their own switch |
| `--no-history` | The local history of what the server observed. Nothing is written, and an existing store is not read back |
| `--no-annotations` | Saved goals, expected outcome lines, readings and local group labels. Nothing is shown or saved, and the page offers no field |
| `--no-focus` | Raising a session's terminal. No focus command runs, no terminal identity is recorded, and the page is offered no raise control. `--no-events` turns it off as well |
| `--no-observer-model` | Every model call, including goal summaries, session summaries, reader-requested analyses and unasked checks. It overrides `--unasked-readings` for both Claude Code and Codex |
| `--no-reach` | Off-machine reach nudges. Outbound webhook nudges are disabled for this run |

[options.md](../../compass/skills/compass/reference/options.md#options) owns the full option reference.

## Select the Claude reading model

Start the dashboard with `--claude-reading-model claude-sonnet-5` to select the Sonnet 5 baseline.
The default requests `claude-sonnet-5-5`. Use an explicit Sonnet or Opus generation 5 or later ID;
floating aliases such as `sonnet` are refused. An account that cannot use the chosen model gets a
failed reading, without a retry on another model. A daemon respawn keeps your selection.
**What is sent** in **Is it on track?** names the selected Claude model.
[SECURITY.md](../../SECURITY.md#amended-2026-10-05-claude-reading-model-baseline) owns the admission policy.

## Move the history's two bounds

The history keeps 14 days of observations inside a 1 MiB file, and both figures are flags rather
than constants:

```bash
python3 "<skill-dir>/launch.py" "<skill-dir>/server.py" --history-days 3 --history-max-bytes 262144
```

Either one alone still applies: narrowing the window drops what falls outside it, and the cap drops
the oldest first once the file would exceed it. Neither accepts zero or a negative number: a window
of zero days is a store that evicts everything it records, and `--no-history` is the switch for
turning the store off. A `--daemon` respawn carries whichever of the two you moved, so a restart
cannot widen a bound you tightened. What leaves the file is gone from it, so raising a figure back
afterwards brings nothing with it.
