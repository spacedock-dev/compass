# Compass for Paseo: plan

See the [plugin design record](../../design-paseo-plugin.md) for the contract with the board,
the owner's rulings and the measurements behind them. The mockup predates those rulings.

The work is tracked in the private GitHub project [Compass for Paseo](https://github.com/orgs/spacedock-dev/projects/5), in five milestones of this repository. This file is transient: [#1444](https://github.com/spacedock-dev/compass/issues/1444) moves what must last into the design records and deletes it once the plugin is listed.

## Decided

On 2026-12-12 the owner chose the folder and id `compass` beside `spacedock-review/`
in [paseo-plugins](https://github.com/spacedock-dev/paseo-plugins).
The [folder decision](https://github.com/spacedock-dev/compass/issues/1416) follows that
repository's conventions, CI, install test, Release Please and release process. Listing
media use package-relative paths. The six registry checks join the shared release checklist.
Issues and milestones stay in Compass.

The owner approves each public post first
([#1419](https://github.com/spacedock-dev/compass/issues/1419),
[#1443](https://github.com/spacedock-dev/compass/issues/1443)).
The registry categories are Workspaces, then Sidebar.

## Owner rulings (2026-12-12)

See the [owner rulings](../../design-paseo-plugin.md#owner-rulings) in the plugin design record.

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

See [what the spikes measured](../../design-paseo-plugin.md#what-the-spikes-measured) for Paseo and Compass.

### The Paseo registry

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

- The [contract and rulings](../../design-paseo-plugin.md) live here in Compass.
- The mockup and reference images: the plugin's `design/` folder in paseo-plugins ([#1430](https://github.com/spacedock-dev/compass/issues/1430)).

## Rules the plugin keeps

See the [rules shared with the board](../../design-paseo-plugin.md#rules-shared-with-the-board).
