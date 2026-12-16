# Reach nudges away from the desk

## Before you start

- Set `SKILL` to your Compass skill directory, as [Several installed copies](26-troubleshooting.md#several-installed-copies) shows.
- An HTTPS webhook URL you provide, such as an ntfy topic.
- **Security.** The payload holds two count integers and never session IDs, paths, titles or prompt text. [SECURITY.md](../../SECURITY.md#off-machine-nudges-reaching-the-operator-away-from-the-desk) has the full contract.

When configured, Compass can post a scalar count to an HTTPS webhook URL you provide when
sessions need input or finish unread while you are away. HTTP is refused because the URL
contains a credential. Set it:

```bash
python3 "<skill-dir>/launch.py" "<skill-dir>/server.py" --reach-url "https://ntfy.sh/my-topic"
```

The URL can also be set via the `COMPASS_REACH_URL` environment variable or saved in
`~/.compass/reach_url`. The payload contains only two count integers (`needs_input` and
`finished_unread`) and never includes session IDs, paths, titles, or prompt text. Outbound
nudges are disabled by default and can be suppressed for any run with `--no-reach`. See
[SECURITY.md](../../SECURITY.md#off-machine-nudges-reaching-the-operator-away-from-the-desk) for the
full security contract.

## Check it worked

1. Start the dashboard with the URL, and let a session finish its turn or wait on you.
2. Within a minute, your topic receives one post whose body is the two counts and nothing else, for example
   `{"finished_unread": 1, "needs_input": 0}`.

The dashboard never logs or serves the URL, so nothing on the board shows it. The receiving end is the check.

If nothing arrives, the URL is not HTTPS, quiet hours or `--no-reach` hold it back, or the counts have not changed since the last post (it
waits a minute between posts). To test the destination alone, post the same body yourself with `curl`. This ran against a local HTTPS
receiver, not a topic.
