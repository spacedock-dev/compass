# Alert once on a workflow stage

1. On the project page, open **Show technical details**.
2. Find the workflow stage conditions, choose
   a declared stage and press **Save**.

The first observation establishes a baseline. A later observed entry into the selected stage
trips the condition once. Already being at that stage does not trigger it, and an observation gap
does not imply a crossing.

## Before you start

- A running dashboard. [Start, check and stop the dashboard](../../HOW_TO_USE_TERMINAL.md#start-check-and-stop-the-dashboard) says how to start one.
- A project whose workflow declares stages.

Rearm permits another entry alert. Saving the same stage preserves its latch; changing the stage
starts a fresh baseline. Projects keeps saved conditions visible and removable after their source
session disappears. The card distinguishes a suspended source, a failed save and the notification
service's response. A service accepting an attempt does not prove a banner appeared.

## Check it worked

1. Reload the project page and open **Show technical details**. The condition is listed under the stage you chose.
2. Move one of the project's items into that stage. Compass raises one notification the first time it sees the entry, and the card
   shows what the notification service answered.

If nothing is raised, the project was already in that stage when you saved (that sets the baseline), the dashboard missed the move,
quiet hours are on, or it was started with `--no-tripwires`. An answer of accepted does not mean a banner was drawn.
This was not run for this guide: it needs a project with declared stages.
