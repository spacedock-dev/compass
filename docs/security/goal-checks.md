# Security: goal checks

This page is part of Compass's [security policy](../../SECURITY.md). It holds what a goal check
puts into a Claude Code session, who can set one off, what is kept, and what is not protected.

## What a goal check does

A goal check asks the agent in one Claude Code session to go through the goal you saved, finish what
it can and say what is still open. It is off until you turn it on for that session, and turning it on
approves the exact saved words. Codex and every other agent are refused.

When the agent pauses, Compass's Stop hook asks the dashboard whether a check is due. If one is, the
hook hands Claude Code a fixed note that quotes your approved words and is signed by Compass. Nothing
is typed into a terminal and Compass calls no model. The note says it is routine, and never says how
the work is going.

**What leaves the machine.** The note becomes part of the session: its context, its transcript and
what Claude Code sends to its model provider. The agent may do more work, use more tools and spend
more because of it. Its reply is part of the session as well.

## What limits it

- **The words.** Compass compares the saved goal with the words you approved each time. Any
  difference sends nothing until you approve again. Compass's own opinion, a correction and another
  session's text are never put in a note.
- **The setting.** `ask` sends nothing by itself. `finish` sends one automatic check for each goal and
  6 for the session. `keep` sends 3 and 12. Automatic checks are at least 10 minutes apart and need new
  work. The session limit starts again only when you approve again.
- **The computer.** At most 12 checks in an hour across every session, yours included.
- **Your own press.** One waits for the agent's next pause, for up to 12 hours. It ends when you
  cancel it, the words change, you turn checks off or the session ends.
- **Off.** `--auto-steer --off` and `--auto-steer cancel` change the record on disk and need no
  dashboard. Pause all AI use and `--no-observer-model` stop every check. With no dashboard running,
  no check is sent.

## What is an instruction and not a control

The note tells the agent that a check gives no new permission. It also says that if a step would
delete, publish, send or spend something, and you have not already said yes to that step, the agent
must leave it undone, report that line as Still open and ask you. The message you copy for a stopped
agent says the same.

**These are words the agent reads. Nothing in Compass enforces them.** An agent can misread or ignore
them. What it is able to do is set by Claude Code's own permissions for that session, so set those for
what you would accept while you are away. A check may prompt ordinary work on a line you approved, even
where the agent had stopped to ask you about it.

**The answers are the agent's own claims.** Compass reads the list at the end of the reply and shows it
as what the agent said. It does not check it. A line the agent did not answer clearly is shown as "The
agent didn't say", never as done.

## Who can set one off

`POST /api/auto-steer` turns checks on, changes the setting, asks for a check, cancels one and marks one
not useful. It answers only this computer, or a reader signed in under `--login-proxy`, and refuses
another site's page. It does not prove who called: any program running as you can call it. The record of
where an approval came from is a label and not proof.

Inside a session, Compass turns checks on, turns the setting up or takes `auto-steer now` only after it
finds that you typed that command. Each typed command counts once. Turning checks down, `cancel` and
`off` never wait for that. That stops an agent
following the skill from turning itself on by mistake. It does not stop one that calls the route.
From a shell, approval needs a terminal and a typed yes.

The hook's three routes, `POST /api/auto-steer/offer`, `/claim` and `/confirm`, need the per-run token
from the dashboard's owner-only state file. Each check has an ID that works once and lives 5 seconds, so
a late or repeated answer sends nothing.

**A hostile program running as you is not stopped.** It can read the token, forge the records, change
the saved goal and approve it, or call the routes. The single-use ID prevents mistakes and repeats, and
does not protect against that.

## The force-quit gap

A waiting check is dropped when the session ends, by Claude Code's SessionEnd hook. If Claude Code is
killed, or the machine loses power, that hook never runs and the check stays on disk. If you resume that
session within 12 hours of asking, the check can still be sent at its next pause. `--auto-steer cancel`
or `--auto-steer --off` removes it.

## What is read and kept

To decide whether there was new work, and whether a helper is still busy, `auto_steer_rule.worked` and
`auto_steer_rule.waiting_on_helpers` read the last 16 MB of the session's transcript. The first reads each
tool call's `input` for a command, only to see whether it is a commit, push, merge or pull request. The
second reads a `SendMessage` call's `input` for who it was sent to, and one result field for the name of a
helper that was started. None of that is kept. A third read looks for the note and the reply that follows it.

`~/.compass/auto-steer/` holds one owner-only file for each session you turned checks on for, named by the
session's ID: the setting, a digest of the approved words, a waiting check, and the checks sent. The newest
20 keep their full text, which quotes your goal, and up to 4,000 characters of the agent's reply after
credential redaction. `released.json` beside them holds the times of the last hour's checks. Turning checks
off keeps the file, so the limits are not reset by turning them on again. Nothing deletes these files for
you, and `--forget` does not touch them. Delete the folder to clear them, which also turns every check off.
