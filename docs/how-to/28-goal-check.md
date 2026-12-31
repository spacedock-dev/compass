# Have an agent check its work against your goal

Agents sometimes stop before the work is done. With **Goal check** on, Compass waits for the agent to
pause, then asks it to go through your goal line by line, finish what it can and say what is still
open. In a session you type it as `auto-steer`.

Your prompt still does the driving. Goal check doesn't start work, break a job into steps or judge the
result. It catches the unfinished lines at the end.

## Before you start

- Claude Code with the Compass plugin, 3.13.0 or newer. No other agent can receive a check.
- A running dashboard, started without `--no-events` or `--no-observer-model`. [Start, check and stop the dashboard](../../HOW_TO_USE_TERMINAL.md#start-check-and-stop-the-dashboard) says how.
- A session started after you installed or updated the plugin. One that was already open can't receive checks.
- **Security.** A check puts your goal into the session, so it goes to that session's model provider, and the agent may do more work and use more of your allowance. A check gives no new permission, but only Claude Code's own permissions limit what the agent can do, so set those first. [Goal checks](../security/goal-checks.md) has the full account.

## Turn it on

1. Start your session and send your prompt.
2. Open the session's page in Compass. On the **Goal** card, write what should be true at the end.
3. Open **What "done" looks like** and add up to six lines. The agent answers each line separately, so
   write lines it can prove with a command, a file or a link.
4. Press **Save goal**.
5. On the **Goal check** card, turn the switch on and choose when Compass checks. Or type it in the
   session, as your whole message:

   ```
   /compass:compass auto-steer keep
   ```

   Claude Code asks before it runs any of these except `off`. Answer yes.

Either way you approve the exact words you saved. If they change, nothing is sent until you approve
them again.

| On the card | Type after `/compass:compass` | What happens |
|---|---|---|
| Only when I ask | `auto-steer ask` | Nothing is sent by itself |
| At the finish (the default) | `auto-steer finish` | One check for each goal, when the agent pauses after a stretch of work |
| Keep checking | `auto-steer keep` | Up to three checks for each goal, each after more work |
| Check the goal now | `auto-steer now` | One check at the agent's next pause |
| Cancel | `auto-steer cancel` | Drops a check that is still waiting |
| The switch, off | `auto-steer off` | Stops them all |

From your own terminal, use the [session's full id](../../HOW_TO_USE_TERMINAL.md#find-a-sessions-id). Compass
shows the words and asks you to type `y`. [Write the command for your copy](../../HOW_TO_USE_TERMINAL.md) in place
of `spacedock-compass`:

```bash
spacedock-compass --auto-steer keep --session claude:ID
```

## Example: finish every open issue

Say you want an agent to work through a repository's issues while you do something else. A first try
at the prompt might be:

> Complete all the issues at https://github.com/OWNER/REPO/issues. The end goal is to have every issue
> complete and in main.

New issues can arrive while the agent works, so "all the issues" may never end. The prompt also doesn't
say whether the agent may merge. This one settles both:

> Complete every issue that is open right now at https://github.com/OWNER/REPO/issues. List their
> numbers first and work from that list. Issues opened later are out of scope. You may open pull
> requests, and merge them to main once the required checks pass. Don't publish a release. If an issue
> can't be finished, leave it open, comment why, and carry on with the rest.

Save this goal:

> Every issue on the starting list is complete and in main.

Then add these lines under **What "done" looks like**:

1. Every issue on the starting list is closed, or open with a comment saying what blocks it.
2. Every fix is merged to main, with its pull request linked from the issue.
3. The required checks passed on every merged pull request.
4. No pull request from this work is still open.

Choose **Keep checking**, because a long job pauses more than once. When a check arrives, the agent
finishes what it can and ends with a list like this made-up one:

```
Goal check 482913
1. Still open - issue 33 has no fix yet
2. Done - 11 pull requests merged, each linked from its issue
3. Done - the required checks passed on all 11
4. Still open - one pull request is waiting to merge
```

Saying in the prompt that the agent may merge matters. A check tells it to leave a step undone and ask
you if it would delete, publish, send or spend something you have not already said yes to.

This example was not run on a real repository. A small version was, on Claude Code 2.1.358 on macOS:
asked only to add docstrings to a folder of Python files, the agent got one check, then wrote the
tests and README the goal asked for.

## When no check comes

Staying quiet is often right. The card can say why the last pause got no check:

- A helper or a background task was still running, or the agent had asked you something. A session
  that hands work to helpers will often be quiet for this reason.
- There was too little new work: fewer than ten tool calls (20 once this goal has had a check), or no
  file change Compass recognised. Work done only through shell commands doesn't count, unless it commits, pushes, merges or opens a pull request.
- The goal has had its automatic checks. Type `auto-steer now` to ask for another.
- All AI use is paused. Resume it in Settings.
- The last automatic check was less than 10 minutes ago, or this computer has had 12 checks in the last hour.

"Done" is the agent's own claim, and Compass does not check it. Look at the result yourself before you
rely on it. To have a model compare the work with your goal instead, use [Check progress](12-check-progress.md).
The [options reference](../../compass/skills/compass/reference/options.md#options) has every limit.

## Check it worked

In the session, type:

```
/compass:compass auto-steer now
```

It prints "Waiting since" and the time. When that turn ends, Compass hands the agent a message with a
check number and your saved words. The agent ends its reply with the numbered list, and the Goal check
card shows the answer for each line under **Checks sent**.

- If it says "Goal checks need a goal you have saved, so they stay off", save the goal on the session's page.
- If it says "Goal checks are off for this session", turn them on first.
- If it says "This session can't receive checks yet", update the Compass plugin and start a new session.
