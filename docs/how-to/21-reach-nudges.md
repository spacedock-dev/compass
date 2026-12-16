# Reach nudges away from the desk

## Before you start

- Set `SKILL` to your Compass skill directory, as [Find the copy your commands will run](01-find-your-launcher.md) shows.
- An HTTPS webhook URL you provide, such as an ntfy topic.
- **Security.** The payload holds two count integers and never session IDs, paths, titles or prompt text. [SECURITY.md](../../SECURITY.md#off-machine-nudges-reaching-the-operator-away-from-the-desk) has the full contract.

When configured, Compass can post a scalar count to an HTTPS webhook URL you provide when
sessions need input or finish unread while you are away. HTTP is refused because the URL
contains a credential:

```bash
python3 "<skill-dir>/launch.py" "<skill-dir>/server.py" --reach-url "https://ntfy.sh/my-topic"
```

The URL can also be set via the `COMPASS_REACH_URL` environment variable or saved in
`~/.compass/reach_url`. The payload contains only two count integers (`needs_input` and
`finished_unread`) and never includes session IDs, paths, titles, or prompt text. Outbound
nudges are disabled by default and can be suppressed for any run with `--no-reach`. See
[SECURITY.md](../../SECURITY.md#off-machine-nudges-reaching-the-operator-away-from-the-desk) for the
full security contract.
