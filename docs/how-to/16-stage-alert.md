# Alert once on a workflow stage

On the project page, open **Show technical details**, find the workflow stage conditions, choose
a declared stage and press **Save**. The first observation establishes a baseline. A later observed entry into the selected stage
trips the condition once. Already being at that stage does not trigger it, and an observation gap
does not imply a crossing.

## Before you start

- A running dashboard. [Start, check and stop the dashboard](../../HOW_TO_USE_TERMINAL.md#start-check-and-stop-the-dashboard) says how to start one.
- A project whose workflow declares stages.

Rearm permits another entry alert. Saving the same stage preserves its latch; changing the stage
starts a fresh baseline. Projects keeps saved conditions visible and removable after their source
session disappears. The card distinguishes a suspended source, a failed save and the notification
service's response. A service accepting an attempt does not prove a banner appeared.
