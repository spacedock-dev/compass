# Stop a dashboard, and unstick a port

## Before you start

- Set `SKILL` to your Compass skill directory, as [Several installed copies](26-troubleshooting.md#several-installed-copies) shows.

```bash
COMPASS_HOME="$HOME/.compass" python3 "$SKILL/launch.py" "$SKILL/server.py" --port 4553 --stop
```

For a port that stays held, or a server wedged badly enough that it no longer answers HTTP,
match only *listening* sockets; without that filter these also match connected clients,
including the browser's network process:

```bash
# macOS, Linux, WSL (lsof is absent on many minimal images; fuser is the fallback)
lsof -ti tcp:4553 -sTCP:LISTEN | xargs kill
fuser -k 4553/tcp
```

```powershell
# Windows PowerShell
Get-NetTCPConnection -LocalPort 4553 -State Listen |
  ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }
```

```bat
:: Windows cmd, typed at the prompt. Inside a .bat file write %%a for %a.
for /f "tokens=5" %a in ('netstat -ano ^| findstr "LISTENING" ^| findstr ":4553"') do taskkill /PID %a /F
```

Substitute your port. The port commands above were copied from the skill and not run for this guide.
The cmd form matches any port whose digits contain the string (`:4553` also matches `:45530`), so
prefer PowerShell on Windows.

A dashboard removes its own state and origin record on a clean exit. On the next start, Compass
recovers a dead target record when its provenance and the free local port allow it. Unknown
provenance preserves an origin-aware record; its exact filename appears in the refusal. A record
on another port does not block starting the selected port. If the browser works but a command
cannot reach the dashboard, run it from that dashboard's own terminal. Verify a dashboard
is gone in the environment where it ran before removing only its named state and origin files.
Each state file holds capability tokens; do not share it. The small `.json.lock` files
keep state publication and removal serialized. The [security contract](../../SECURITY.md#process-lifecycle-written-paths-and-apishutdown)
explains the legacy cleanup exception and the shared-machine-ID limit on reboot recovery.
