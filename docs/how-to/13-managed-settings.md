# When Claude Code settings stop a check

Session summaries and the Live monitor run through your Claude Code, and so do Find goal and
unasked checks when Claude Code reads the session. Each session has one reader, chosen before the
press. Find goal sends a Claude Code session to Claude Code and a session from any other harness,
Codex's included, to Codex, each falling back to the other CLI only when the first cannot run.
Unasked checks send a Codex session to Codex and every other session to Claude Code, with the same
fallback. The Codex paragraph below covers the Codex reader. Before each call, Compass reads the
Claude Code settings your organization manages. If those settings could send the call somewhere Compass cannot name, or run a command of their own, Compass
does not start it, and nothing is sent or charged for it. Find goal and the Live monitor say so
beside their control, a summary says so on its card, and `--summary` and `--monitor` say so in the
terminal. An unasked check skips without a note, because nothing was spent. Check progress applies a stricter
form of the same policy and says so in its own words.

## Before you start

- Read access to the settings files named below. If your organization manages the setting, ask whoever manages it.
- **Security.** When a managed setting could send the call somewhere Compass cannot name, Compass does not start it, and nothing is sent or charged for it.

To find the setting:

1. Open the managed settings file: `/Library/Application Support/ClaudeCode/managed-settings.json`
   on macOS, `/etc/claude-code/managed-settings.json` on Linux. Open every `.json` file in the
   `managed-settings.d` folder beside it too.
2. Open `remote-settings.json` in your Claude Code folder (`~/.claude`, or the folder
   `CLAUDE_CONFIG_DIR` names). Claude Code keeps it as its copy of the settings your organization
   sends from its Claude account.
3. In each file, look for any of these:
   - a helper command: `apiKeyHelper`, `awsAuthRefresh`, `awsCredentialExport`, `gcpAuthRefresh`,
     `otelHeadersHelper` or `policyHelper`;
   - a login gateway: `forceLoginGatewayUrl`, or `forceLoginMethod` set to `gateway`;
   - `forceRemoteSettingsRefresh` set to `true`;
   - telemetry that logs a call's words, in the file's `env`: `OTEL_LOG_USER_PROMPTS`,
     `OTEL_LOG_TOOL_DETAILS`, `OTEL_LOG_TOOL_CONTENT`, `OTEL_LOG_ASSISTANT_RESPONSES` or
     `OTEL_LOG_RAW_API_BODIES` turned on, or `ENABLE_BETA_TRACING_DETAILED` with a
     `BETA_TRACING_ENDPOINT`;
   - in `remote-settings.json` only, any key other than `$schema`, `channelsEnabled`,
     `companyAnnouncements`, `cleanupPeriodDays`, `includeCoAuthoredBy`, `attribution`, `hooks`
     and `disableAllHooks`.

Metrics export on its own (`CLAUDE_CODE_ENABLE_TELEMETRY` with an OTLP endpoint) does not stop a
check. These stop it without any of the keys above:

- `managed-mcp.json` in `/Library/Application Support/ClaudeCode/` on macOS or
  `/etc/claude-code/` on Linux, even when its `mcpServers` map is empty: Claude Code refuses
  the strict MCP configuration every reading uses, so Compass stops before charging;
- a configuration profile for Claude Code under `/Library/Managed Preferences` on macOS, which
  Compass cannot read;
- `CLAUDE_CODE_MANAGED_SETTINGS_PATH` set in the dashboard's environment;
- a `CLAUDE_CONFIG_DIR` that is not a folder you own and only you can write to, or that sits inside a
  folder another account can write to (a sticky folder such as `/tmp` is fine);
- a settings file Compass cannot read as plain JSON: a syntax error, a key given twice, or an
  `env` value that is not text;
- a settings file over 1 MiB, or one that is not a regular file;
- more than 64 entries in the `managed-settings.d` folder;
- a relative `HOME` in the dashboard's environment, or an account with no home folder or user name;
- a managed file that sets `agent`, or sets `HOME`, `USER`, `CLAUDE_CONFIG_DIR` or
  `CLAUDE_CODE_MANAGED_SETTINGS_PATH` in its `env`.

On Windows and under WSL, only the `CLAUDE_CONFIG_DIR` check applies.

When Codex reads the session, Find goal and unasked checks stop for two other reasons. One is a
`CODEX_HOME` that is not a folder you own and only you can write to, or that sits inside a folder
another account can write to (a sticky folder such as `/tmp` is fine), because that folder chooses
the account the call signs in as. The other is no private folder for the call to run in: Compass makes
one under your private `$XDG_RUNTIME_DIR` on Linux, or under the Compass state directory when
that path does not name your account. On macOS it uses the private system temporary folder.
Shared ancestors, including `/tmp`, and paths naming your account are refused. Find goal names both causes in one sentence,
so check each.

If the setting is yours to change, change it and press again. Compass reads these files before every
call, so a changed file needs no restart. A changed `CLAUDE_CONFIG_DIR` or
`CLAUDE_CODE_MANAGED_SETTINGS_PATH` reaches Compass only after you restart the dashboard from a
shell that has it. Turn the Live monitor on again in the session's **AI use and privacy** tab under **Show technical details**. If your organization manages the
setting, it is doing what they set it up to do, so ask whoever manages it. Compass does not run
these checks around it.
