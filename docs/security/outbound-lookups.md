# Security: quota reads and update checks

This page is part of Compass's [security policy](../../SECURITY.md). It holds the sections on the
two lookups that run by default: usage quota reads and daily update checks. They moved here whole
from SECURITY.md, which keeps the invariants, the accepted exposures, the summary of what launches
and what sends, and how to report a vulnerability.

## Daily update checks

The dashboard server's background release lookup is on by default. It runs after server startup
and on the first tick after each UTC midnight. No hook sends the request, and startup does not wait for it. An unreachable
source shows no error. The UTC attempt day is saved atomically before sending, under an OS lock
shared by servers using the same Compass home. A failed check is not retried that day. If the
attempt cannot be saved or locked, or an existing attempt history is unreadable or invalid, nothing
is sent. The last successful answer and its time are
kept separately from the attempt day in `compass-update-check.json` for the version notice.

When the dashboard starts, its launcher prints a newer stable version from that saved answer to
stdout, once startup succeeds. The hint never goes into the daemon log. It reads only the local
cache; it adds no request and does not wait for the background check. The terminal reads the saved
answer once per successful start; the dashboard shows later answers on its next refresh. Both off
switches below also suppress the terminal hint. Short operations such as `--version`, `--status`
and `--footer` print no update hint.

The request is exactly:

```text
GET https://spacedock.md/latest-release/compass
User-Agent: compass/<version> (<os>; <arch>[; ci][; internal])
```

`version` is the installed Compass version without a leading `v`, or `unknown` when unavailable
or invalid. There is no query string. `os` is `darwin`, `linux`, `windows`, `freebsd` or `unknown`; `arch` is `arm64`, `amd64` or `unknown`.
The `; internal` token appears only when the saved internal flag is on or `SPACEDOCK_INTERNAL=1`;
a development build alone is not internal. `--internal` shows the effective marker and `--internal on` or
`--internal off` saves it in `compass-internal.json` in the Compass home. The environment override
still applies when the saved flag is off.

Only when `CI`, trimmed of ASCII whitespace and ASCII case-folded, is `1`, `true`, `yes` or `on`,
the User-Agent also carries `; ci`, before `; internal` if both apply. This is the only header
Compass sets, beyond the standard headers urllib adds. There is no identifier, session content or
other counting field, and no separate counting request. The client uses Python's standard-library
urllib, ignores proxy settings, refuses non-HTTPS targets and follows no redirect, including a redirect to HTTPS.
A five-second whole-exchange deadline covers DNS, connection, headers and body. A timed-out DNS
lookup cannot start a connection later.

Use `--no-update-check` or turn off **Look for new versions once a day** in Settings to stop
this request. The saved preference persists across restarts in `compass-settings.json`, for a
server started by any harness. Unreadable or damaged saved preferences also stop checks; absent preferences
use the build default. The CLI flag also reaches a daemon started automatically by `--drift`.
No environment variable turns the check off. Dismissing the dashboard's version notice is
remembered for that version in browser storage; it does not turn checks off.

The route counts the lookup itself, deriving counting fields from the User-Agent; it ignores
all query parameters except its existing `prerelease=1` selector. Compass uses the stable plain URL.
spacedock.md counts each lookup in PostHog without sending it an IP address. It also counts it in
Plausible with the caller's IP address and user agent. Plausible does not store the address or user
agent, but uses them for a daily visitor hash and derives approximate location from the address.
Checks carrying the `; ci` User-Agent token are not counted. The
[install-tracking record](../design-install-tracking.md#what-the-route-does-with-a-lookup)
explains the counting and its limits.

## Usage quota reads (the quota fetcher)

The quota feature sends credentials but no session content. When the usage feature is on, the server polls each
supported vendor's usage endpoint so the dashboard can show quota windows: how much of the 5-hour
and weekly limits is used and when they reset, or for a vendor that meters spend rather than
requests, how much of the monthly billing period's allowance is used and when the cycle ends.

What is sent: the vendor's own OAuth access token, read from where the harness keeps it (the macOS
Keychain, or the harness's credential file on other platforms), carried in the request's
authorization header. Nothing else. No transcript content, no prompts, no paths, no project names,
no machine identifiers. What comes back is quota numbers: window utilization, reset times, and
per-limit entries. Session data never appears in either direction.

The endpoints, named exactly:

1. Anthropic (Claude Code, and any harness signed in with the same Claude subscription):
   `GET https://api.anthropic.com/api/oauth/usage` with the `anthropic-beta: oauth-2025-04-20`
   header.
2. Cursor: `POST https://api2.cursor.sh/aiserver.v1.DashboardService/GetCurrentPeriodUsage` with an
   empty JSON body and two headers, the bearer authorization and `Content-Type: application/json`.
   This is the RPC the Cursor CLI itself calls for its own `/usage` command, against the backend the
   CLI's config records. The credential is the session token in the macOS Keychain under the service
   name `cursor-access-token`. Read this next part before trusting the name: Cursor stores the
   identical value under `cursor-refresh-token`, so unlike Claude's quota-scoped token this one can
   also mint new sessions. Compass sends it as a bearer token and never exchanges it, and the
   never-refreshed rule below is what keeps that true. macOS only, because that is the only platform
   where the token's location has been verified; elsewhere Cursor is absent from the band rather than
   read from a guessed path.
3. Codex: no endpoint. Codex writes rate-limit snapshots into its own session files, and Compass
   reads them from disk like every other store.
4. Copilot: no endpoint. Copilot records its own per-request AI Unit consumption in a local session
   store, and Compass reads that from disk. Its remaining entitlement is not published locally and
   is not fetched.

No other vendor is polled. A new vendor's endpoint must be named here before it ships. These
endpoints are not documented for third-party use: a vendor can change, break, or block them at any
time, and a failed poll means an empty tile, never a retry storm.

How the request travels: over HTTPS only, straight to the named host. The client refuses any URL but
the two above before resolving anything, reads no proxy setting from the environment or the system,
and follows no redirect, so a 3xx answer ends the poll with no second request. One deadline (ten
seconds) covers DNS, connection, headers and the body, so a response that trickles in cannot hold a
vendor's poll open. This is the same transport the daily update check uses.

Token handling is read-only, one way, and never expands:

- The token is never refreshed. Refreshing from outside the harness can race the harness for its
  own session. A token the harness would refresh by itself, or one a vendor refuses, switches that
  vendor's usage display off and says which of the two happened; the remedy always belongs to the
  harness. This rule is what bounds the Cursor credential noted above: a value that could mint
  sessions is only ever presented as a bearer token, so the extra capability is never exercised.
- The token is never written to disk, never logged, and never served. `/api/data` and every other
  loopback endpoint must not carry it, in any form.
- Reading the token adds no write access anywhere. Harness stores stay read-only.
- The token is sent as read, less surrounding whitespace, or not at all. A token holding any other
  character outside visible ASCII, such as a line break, is refused before a request is built, and
  that vendor stays out of the band as it does when no token can be read.

Consent and the off switch: the feature is on until the reader turns it off, and the line saying so is
on screen whenever it can act. Your AI allowance at the top of Sessions and the project's Usage
and alerts view say that quota is read with the Claude Code and Cursor logins on this machine and
that no session content is sent. Choose Turn off quota reading to stop it for this browser origin.
The line then states the off state and offers Turn on quota reading. In Settings, **Show my AI
allowance** offers **Turn off** and **Allow** for the same browser choice. `--no-usage` disables
the feature for a run regardless of the stored setting.
With the feature off, Compass's network surface is exactly the three loopback-bound kinds of component
described in [Scope](../../SECURITY.md#scope), and nothing is fetched.

**Amended 2026-10-27 (owner): on until turned off.** The page now adds `usage=1` to every request unless
the stored answer is `declined`, so an unanswered page, an unrecognisable stored value and storage the
browser will not read all fetch. The four-sentence question that used to stand before the first fetch is
gone; the one line above replaces it. Nothing else in this section moved: what is sent, the endpoints, the
token handling, the five-minute floor, the server's refusal of the parameter on a document navigation, and
`--no-usage` are unchanged. The paragraph below records the rule this replaced.

**Answered, not assumed, a change of 2026-09-04, replaced 2026-10-27 by the amendment above.** The mechanism is the `usage=1`
parameter: the server fires the fetch for no request that omits it, and the page adds it only while
the stored answer is `granted`. So an unanswered disclosure reads no credential and makes no
request, and neither does a declined one, and an unrecognisable stored value counts as unanswered.
The server enforces its own half rather than trusting the page: it ignores the parameter on a
document navigation, so a cross-site link that opens `/api/data?usage=1` in a tab is served the
body and arms nothing. That check is what makes the sentence above a property of the system and
not only of the page's URL builder.
This paragraph previously described the banner as shipped when the page had no banner, no configure
control and no stored setting at all: the next-UI promotion had dropped them, the page consequently
sent the parameter never, and nothing failed because nothing bound this paragraph to the page. The
promise was true only because the feature never acted. Restoring the surface and making the page
ask, in that order, repaired it. `frontend/src/capacity/UsageConsent.test.tsx` and `frontend/src/api/bootstrap.test.ts` bind the builder and the mount, and
`test_quota.NoFetchWithoutConsentTest` binds the server's refusal, so neither half can go missing
again without a red test.

Polling posture: responses are cached, and at most one request per vendor is made every five
minutes. No polling happens while no dashboard page is connected. `--diagnose` never triggers a
fetch; its output stays a report of local paths only.

A violation of any boundary in this section is a security bug: a request carrying anything beyond
the token, a token reaching a log or a loopback response, a refresh attempt, an unlisted endpoint
(including one reached by a redirect or through a proxy), or a fetch with the feature off.

Not every harness needs that request. One publishes its own quota to a user-configured command:
Antigravity pipes a state payload, including a `quota` object, to whatever its status-line setting
names, and a user who points that at `POST /api/usage` gets the same display with no credential
read and no outbound request at all. That payload also carries an account email and a transcript
path, so the receipt is never stored or served as it arrived: only the derived window percentages
and reset times are kept, built into a fresh record field by field. `--no-usage` stops this too: the
quota fields are dropped before storage, so nothing is retained and nothing reaches the band, and
the request still succeeds so a status line never sees an error. The dashboard's own switch is
narrower, and deliberately so. It governs the outbound fetch and the display, which is all it can
govern for a harness that publishes its quota locally: with it off, a pushed receipt is still kept
and still served on the loopback port, exactly as a disk-read tile (Codex, Copilot) is. Withdrawing
retention for a run is what `--no-usage` is for.

Claude Code can hand its quota over the same way, which matters when the fetch finds no token: Claude
Code can keep its login in a Keychain item whose name it derives from its own environment, and Compass
reads only `Claude Code-credentials` and never searches for another. Claude Code passes its status
line command a JSON payload that, after a session's first reply, carries
`rate_limits.five_hour` and `rate_limits.seven_day`. A user's status line pipes that payload to
`--forward-usage`, which posts the two windows' `used_percentage` and `resets_at` and nothing else:
not the session id, the transcript path, the working folder, the model, the cost or
`rate_limits.spend_limit`. It reaches only `POST /api/usage/claude` on `127.0.0.1`, starts no
dashboard and prints nothing. No credential is read and nothing leaves the machine.

The route admits only a direct loopback peer with no forwarding header, so a board exposed with
`--host` refuses it with 403 to a LAN client even under `--allow-host`. Its body is capped at 2 KiB
on the declared length, before any read. The server rebuilds what it keeps from those four numbers
alone, refusing a percentage outside 0 to 100 and a reset that has passed or lies further ahead than
the window is long, plus five minutes. What it keeps is in memory only, in Claude's own receipt slot,
apart from Antigravity's: per window, a percentage, a reset time, when it was last reported and when
its figure last changed. A body with no usable window stores nothing and erases nothing. A window
drops from the board once its reset passes, or once no session has reported it for the activity
window. Where the credential fetch also has a reading, the two merge into one Claude entry by the
rule in [Q-13](../design-usage-quota.md#q-13); the fetch's per-model rows stay while its weekly
window is the one shown. `--no-usage` drops the windows before storage and still answers success.

The page's Turn off quota reading is a display switch in this browser. It hides Claude's and
Cursor's figures, from either source, in Your AI allowance on Sessions, in a project's Usage and
alerts view and in Needs you's quota warnings, and stops the credential fetch. It does not reach
the server: while it is off, figures Claude Code's status line forwards are still received, kept and
served in `/api/data` on the loopback port, as Antigravity's receipt is. `--no-usage` is what stops
the dashboard keeping them.

Any process on this machine can post to the route, as it can to every loopback route (see Known and
accepted). Within one window it cannot lower a figure, because the higher one is kept. A post with a
later reset does replace the window, so a local process can make the tile read low, but only while
it keeps posting: once the forged window has gone five minutes without a post, the next genuine post
replaces it. Two Claude accounts on one machine share the one slot, because the payload names no
account; when one stops reporting, the other's figures take over after five minutes, at the other
account's next post.
