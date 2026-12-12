# Compass for Paseo: plan

A Paseo plugin that adds a Compass tab beside each session in Paseo's Explorer. The tab shows the session's goal, checks its progress against that goal when the reader presses **Check progress**, drafts a message to steer it back, and badges workspaces whose sessions drifted. Paseo already gives an overview of sessions, so the plugin has no overview page of its own.

The work is tracked in the private GitHub project [Compass for Paseo](https://github.com/orgs/spacedock-dev/projects/5), in five milestones of this repository. This file is transient: [#1444](https://github.com/spacedock-dev/compass/issues/1444) moves what must last into the design records and deletes it once the plugin is listed.

## Decided

- **Where the code lives (owner, 2026-12-12).** A new `compass/` folder in [spacedock-dev/paseo-plugins](https://github.com/spacedock-dev/paseo-plugins), the team's repository for Paseo plugins, beside `spacedock-review/`, using its CI, install test, Release Please and release process. [#1416](https://github.com/spacedock-dev/compass/issues/1416) settled how the folder follows the repository's conventions. Issues and milestones stay here, where the Compass runtime changes also land.
- **The design (owner, 2026-12-12).** The mockup in this folder: a reader-pressed check, Steer back as a draft in the composer, and a workspace row badge. Where it meets Compass's rules, the owner rules in [#1421](https://github.com/spacedock-dev/compass/issues/1421) and [#1422](https://github.com/spacedock-dev/compass/issues/1422).

## Owner rulings (2026-12-12)

Answered one by one in a planning session; each issue quotes them in full.

- **Folder** ([#1416](https://github.com/spacedock-dev/compass/issues/1416), closed):
  - folder and id `compass`;
  - follow every paseo-plugins convention;
  - package-relative listing media;
  - the six registry checks join the shared release checklist.
- **Compass's rules** ([#1421](https://github.com/spacedock-dev/compass/issues/1421)):
  - Put in composer is allowed as an amendment to DEC-16. It is never sent and is registered like Copy.
  - All the owner's paired Paseo apps may read and press. This is recorded as an accepted exposure.
  - The first release supports Claude Code and Codex. Codex sessions show departures with no level.
  - The panel never starts the Live monitor and says when it is on.
  - A press in the panel is a reader's press.
- **Design** ([#1422](https://github.com/spacedock-dev/compass/issues/1422)):
  - A workspace panel that follows the focused agent.
  - Quotes show their number and time, with no Show in conversation button until Paseo ships an entry target.
  - The composer notes live in the panel.
  - Two tiles; What happened only if a source needs no model call; no Full activity.
  - Out of date only after a goal change or when Compass says so.
  - Badge order: Off course, then Out of date, then On track.
  - The meter is kept, and the level word carries the meaning.
  - Goal history is an inline list; the first-press notice shows inline.
  - Compass's own session words, with new glossary rows.
- **Contract** ([#1420](https://github.com/spacedock-dev/compass/issues/1420)):
  - a Compass home setting; the newest healthy board wins;
  - polling: badge 30 s, open panel 10 s, a running check's job 2 s.
- **Public posts** ([#1419](https://github.com/spacedock-dev/compass/issues/1419), [#1443](https://github.com/spacedock-dev/compass/issues/1443)):
  - the owner approves each text first;
  - registry categories are Workspaces, then Sidebar.

## The mockup and its reference images

[mockup.html](mockup.html) is self-contained, with synthetic data; open it in a browser. Its toolbar switches the state of the focused session. Issues show these images pinned to the commit that added them, so they keep working after this folder is deleted.

| Image | State |
|---|---|
| [01-overview.png](images/01-overview.png) | The Paseo window with the Compass tab open, off course |
| [02-panel-not-checked.png](images/02-panel-not-checked.png) | Not checked yet |
| [03-panel-checking.png](images/03-panel-checking.png) | A check running, with Cancel |
| [04-panel-on-track.png](images/04-panel-on-track.png) | On track |
| [05-panel-off-course.png](images/05-panel-off-course.png) | Off course: departure, quotes, Steer back |
| [06-steer-back-in-composer.png](images/06-steer-back-in-composer.png) | After Put in composer |
| [06b-composer-draft.png](images/06b-composer-draft.png) | The drafted message in the composer |
| [07-panel-cant-tell.png](images/07-panel-cant-tell.png) | Can't tell, with a next step and Edit goal |
| [08-panel-out-of-date.png](images/08-panel-out-of-date.png) | Out of date after the goal changed |
| [09-panel-goal-edit.png](images/09-panel-goal-edit.png) | Editing the goal |
| [10-technical-details.png](images/10-technical-details.png) | Show technical details, open |
| [11-show-in-conversation.png](images/11-show-in-conversation.png) | The quoted entry highlighted in the chat |
| [12-workspace-badge.png](images/12-workspace-badge.png) | The workspace row badge |
| [13-after-send.png](images/13-after-send.png) | After the reader sent the drafted message |

[#1423](https://github.com/spacedock-dev/compass/issues/1423) extends the mockup to the states it does not show yet: setup and errors, Codex, the light theme, narrow widths and phones.

## What the research found (2026-12-12)

**Paseo (0.20.2 installed, 0.21.1 latest).**

- The tab must be a workspace panel in the Explorer that follows the focused agent tab. An agent panel never appears in the Explorer's launcher.
- On the daemon, a plugin reads the provider's own session id through `runtimeInfo.sessionId`.
- `insertText` puts text in an agent's composer without sending it.
- Row badges can only poll.
- A plugin RPC times out at 30 seconds, and a subscription's handler starts again after a reconnect, so a check is pressed by one short call and watched by a poll.
- No plugin API opens the chat at one entry; [#1419](https://github.com/spacedock-dev/compass/issues/1419) asks upstream.
- Plugins run unsandboxed and are enabled per daemon.
- The plugin's server runs where the daemon runs, so Compass must run there too.

**Compass.**

- The board's loopback API answers a local process without a token.
- The CLI prints text only, so the plugin reads the API.
- A Paseo-launched Claude Code session is collected like any other, and found by its full session id.
- One session's panel needs three requests today, one of them the whole board. The Runtime milestone adds a single-session read and a batch read for the badge.
- A check runs as a job inside Compass and is reader-pressed. It counts against 100 checks a day.
- Codex sessions show no level, but Steer back ships for them.

**The Paseo registry.**

- To submit: an issue form taking a GitHub folder URL pinned to a tag.
- A bot opens a review pull request and a reviewing agent inspects the code.
- The most common change requests are a missing English screenshot and a missing disclosure of what goes to a model provider.
- Listing media should be package-relative paths, so they are pinned to the reviewed commit.
- Git plugins are resubmitted for every release.

## Milestones

| Milestone | Issues |
|---|---|
| [Discovery](https://github.com/spacedock-dev/compass/milestone/13) | [#1416](https://github.com/spacedock-dev/compass/issues/1416) folder conventions, [#1417](https://github.com/spacedock-dev/compass/issues/1417) agent to session, [#1418](https://github.com/spacedock-dev/compass/issues/1418) Paseo behaviour, [#1419](https://github.com/spacedock-dev/compass/issues/1419) upstream request |
| [Shape](https://github.com/spacedock-dev/compass/milestone/14) | [#1420](https://github.com/spacedock-dev/compass/issues/1420) contract, [#1421](https://github.com/spacedock-dev/compass/issues/1421) rules rulings, [#1422](https://github.com/spacedock-dev/compass/issues/1422) design rulings, [#1423](https://github.com/spacedock-dev/compass/issues/1423) extended mockup |
| [Runtime](https://github.com/spacedock-dev/compass/milestone/15) | [#1424](https://github.com/spacedock-dev/compass/issues/1424) single-session read, [#1425](https://github.com/spacedock-dev/compass/issues/1425) next steps, [#1426](https://github.com/spacedock-dev/compass/issues/1426) entry ids, [#1427](https://github.com/spacedock-dev/compass/issues/1427) batch read, [#1428](https://github.com/spacedock-dev/compass/issues/1428) tiles, [#1429](https://github.com/spacedock-dev/compass/issues/1429) Compass release |
| [Build](https://github.com/spacedock-dev/compass/milestone/16) | [#1430](https://github.com/spacedock-dev/compass/issues/1430) scaffold, [#1431](https://github.com/spacedock-dev/compass/issues/1431) server bridge, [#1432](https://github.com/spacedock-dev/compass/issues/1432) capture harness, [#1433](https://github.com/spacedock-dev/compass/issues/1433) panel on demo data, [#1434](https://github.com/spacedock-dev/compass/issues/1434) live wiring, [#1435](https://github.com/spacedock-dev/compass/issues/1435) Show in conversation, [#1436](https://github.com/spacedock-dev/compass/issues/1436) Steer back, [#1437](https://github.com/spacedock-dev/compass/issues/1437) badge, [#1438](https://github.com/spacedock-dev/compass/issues/1438) setup and errors |
| [Ship](https://github.com/spacedock-dev/compass/milestone/17) | [#1439](https://github.com/spacedock-dev/compass/issues/1439) Compass docs, [#1440](https://github.com/spacedock-dev/compass/issues/1440) listing, [#1441](https://github.com/spacedock-dev/compass/issues/1441) walkthrough, [#1442](https://github.com/spacedock-dev/compass/issues/1442) release, [#1443](https://github.com/spacedock-dev/compass/issues/1443) registry, [#1444](https://github.com/spacedock-dev/compass/issues/1444) retire the plan |

The longest chain of dependencies runs through the rulings and the extended mockup:

#1417 → #1421 → #1422 → #1423 → #1433 → #1434 → #1435 → #1439 → #1441 → #1442 → #1443 → #1444

The Runtime milestone and the scaffold, bridge and harness run beside it.

## Where things will last

- The contract between the plugin and Compass: `docs/design-paseo-plugin.md` ([#1420](https://github.com/spacedock-dev/compass/issues/1420)).
- Rulings on Compass's rules: [docs/design-reading-a-session.md](../../design-reading-a-session.md) and [SECURITY.md](../../../SECURITY.md).
- The mockup and reference images: the plugin's `design/` folder in paseo-plugins ([#1430](https://github.com/spacedock-dev/compass/issues/1430)).

## Rules the plugin keeps

The design records own these; [#1420](https://github.com/spacedock-dev/compass/issues/1420) links each one.

- A check runs only when the reader presses for it.
- Compass does not send anything into a session, except as [#1421](https://github.com/spacedock-dev/compass/issues/1421) rules.
- "On track" means no departure was found in what Compass read, never that the work is done.
- Every Can't tell gives one next step.
- First-layer words come from the [glossary](../../design-calm-compass.md#glossary).
- Evidence shared in public uses demo data only.
