# Usage and quota

This covers the quota reads, one of the [six kinds of outbound traffic](../how-it-works.md#what-can-leave-your-machine)
Compass can make. Quota reads are on: where a harness can be asked,
Compass reads the credential that harness already stored and sends it to that vendor for your usage
numbers. The request carries the vendor's own token and nothing else, behind a five minute floor, and no
session content is sent.

## Before you start

- A running dashboard. [Start, check and stop the dashboard](../../HOW_TO_USE_TERMINAL.md#start-check-and-stop-the-dashboard) says how to start one.
- **Security.** Quota reads send the vendor's own token to that vendor, behind a five minute floor, and no session content. [SECURITY.md](../../SECURITY.md#usage-quota-reads-the-quota-fetcher) owns the contract.

Choose Turn off quota reading in Your AI allowance at the top of Sessions to stop
credential-backed fetches from this browser. You can also use **Turn off** under
**Show my AI allowance** in Settings. Both controls save the same browser choice. Fresh Codex
disk readings and Antigravity receipts can still appear; Claude's figures from its status line are
hidden too ([Show Claude's allowance on the board from your status line](20-claude-status-line.md#show-claudes-allowance-on-the-board-from-your-status-line)). **Turn on quota reading** in Sessions
or **Allow** under **Show my AI allowance** in Settings resumes fetching without a restart.
`--no-usage` disables credential-backed reads and drops forwarded quota for a whole run.
[SECURITY.md](../../SECURITY.md#usage-quota-reads-the-quota-fetcher) owns the contract, including what is
sent, what comes back, and what is never touched.
