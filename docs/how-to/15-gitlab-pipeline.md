# Read a GitLab merge request's pipeline

## Before you start

- `glab` installed and signed in, and a goal that names the merge request by its URL.
- **Security.** Use `--no-ci-read` or switch off **Read pull request status** in **Settings** to stop the read. [SECURITY.md](../../SECURITY.md#pull-request-ci-reads) lists every bound it keeps.

Pressing Check progress reads one merge request's pipeline through your own `glab`, when your goal names the
merge request by its `https://HOST/GROUP/.../PROJECT/-/merge_requests/N` URL. No session record binds a
merge request, so a goal without the URL reads nothing from GitLab. Three things about your `glab`
setup decide whether the read happens. This procedure was not run against a live GitLab server: the read is
built from GitLab's documented answers, and the first press on your own host is the first real test.

1. **Sign in with `glab auth login`.** Compass strips `GITLAB_TOKEN`, `GITLAB_HOST` and `GL_HOST` (and every
   other `GLAB_*` variable) from the `glab` it starts, because `GITLAB_TOKEN` applies to whatever host a command
   names and a goal can name any host. A reader who signs in by `GITLAB_TOKEN` alone is read as signed out.
   Store a login instead, which `glab` keys by host:

   ```bash
   glab auth login --hostname gitlab.example.com
   ```

2. **Keep `glab`'s configuration in its usual place.** Compass reads the host names under `hosts:` in
   `glab-cli/config.yml` under `XDG_CONFIG_HOME` when set, otherwise `%APPDATA%` on Windows or `~/.config` elsewhere, and reads only a
   host that file names. A configuration that lives only under a folder `GLAB_CONFIG_DIR` names is not
   followed, and the card says the config file could not be used. The same message appears if the
   usual file is refused or unreadable. Copy or link that file to the usual path, or sign
   in again with `GLAB_CONFIG_DIR` unset.
3. **Leave the host block on https.** A host whose block sets `api_protocol` to anything but `https`,
   `api_host` to another name, or `skip_tls_verify` to anything but a plain false (`false`, `no`, `off`, `n` or `0`,
   quoted or not; a comment, a tag or a value on the next line counts as not false) is not read, and neither is one whose block holds a key that is not
   a plain name or a line Compass cannot place a key in (a tab, a flow mapping or sequence, a complex key, a tag, a block
   scalar). An anchor, alias or merge key anywhere under `hosts:` leaves no host read at all, since one host's
   anchor can be merged into another's. So does a file that holds a control character other than tab, CR and LF, or a
   line separator such as U+2028, because glab and Compass could disagree on where a line ends. The card says the host is not configured.

Use `--no-ci-read` or switch off **Read pull request status** in **Settings** to stop the read.
[SECURITY.md](../../SECURITY.md#pull-request-ci-reads) lists
every bound the read keeps, the 60 second deadline over the whole GitLab read among them.

## Check it worked

1. Run `glab auth status --hostname gitlab.example.com`, with your host. It reports you as logged in.
2. Press Check progress on a session whose goal holds the merge request's URL. The **Is it on track?** card lists the merge request's
   pipeline and its jobs.

If the read did not happen, the card says why in one sentence: `glab is not signed in, so run glab auth login to let Compass read them`,
`glab’s own configuration does not name that GitLab host`, or `glab’s config file could not be used`. Each matches one step above.
Both were not run for this guide: `glab` was not installed, and step 2 is a model call.

<a name="set-up-the-plan-board"></a>
