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
hidden too ([Show Claude's allowance on the board from your status line](20-status-line.md#show-claudes-allowance-on-the-board-from-your-status-line)). **Turn on quota reading** in Sessions
or **Allow** under **Show my AI allowance** in Settings resumes fetching without a restart.
`--no-usage` disables credential-backed reads and drops forwarded quota for a whole run.
[SECURITY.md](../../SECURITY.md#usage-quota-reads-the-quota-fetcher) owns the contract, including what is
sent, what comes back, and what is never touched.

## Check it worked

1. Open Sessions. **Your AI allowance** at the top lists each harness with a figure, with the share used and when it resets. From a
   terminal, read the same figures:

   ```bash
   curl -s http://127.0.0.1:4553/api/data | python3 -c 'import json,sys; print(json.load(sys.stdin)["usage"])'
   ```

   This reads the dashboard on port 4553; for another dashboard, use its port. An entry such as `{'harness': 'claude', 'state': 'ok', 'fiveH': {'pct': 40, ...}}` is one harness's figure. `[]` means none.

If the list is empty, nothing has reported yet or `--no-usage` is set. A Mac login in a Keychain item Compass does not read leaves Claude
out: [show it from your status line](20-status-line.md#show-claudes-allowance-on-the-board-from-your-status-line). The fetch from
the vendor was not run for this guide: the test home held no login. The figure in the run came from a status line.
