# Security: repository CI and releases

This page is part of Compass's [security policy](../../SECURITY.md). It holds the sections on this
repository's CI and release workflow: dependency checks, the release deploy key and the merge queue
token. They moved here whole from SECURITY.md, which keeps the invariants, the accepted exposures,
the summary of what launches and what sends, and how to report a vulnerability.

## Dependency checks

The repository's `sast.yml` runs non-mutating dependency audits weekly and on pull requests that
change lockfiles or requirements, as well as changes to the checks themselves. npm advisories at
high severity or above fail the check for the project and bootstrap lockfiles. The Python check
queries OSV for every exact version in `requirements-*.txt`, including conditional dependencies
for other platforms, and fails on any returned advisory. It installs no audit tool or dependency.
Only public package names and versions are sent to OSV. npm audit uses the configured public npm
registry. An unavailable or incomplete advisory response fails the check instead of reporting a
clean scan. Neither check rewrites pins or resolves a fix. These jobs hold read-only repository
tokens, no secrets and no persisted checkout credentials. They run in CI, not in an installed
Compass dashboard.

Dependabot proposes npm updates for the root and pnpm bootstrap, pip updates and GitHub Actions
updates weekly. Its fourteen-day cooldown matches the hashed requirements generator's two-week
`--exclude-newer` cutoff for version updates. [Dependabot does not apply cooldown to security
updates](https://docs.github.com/en/code-security/reference/supply-chain-security/dependabot-options-reference#cooldown). A separate step checks newly proposed bot pins, including security updates, against public
registry dates and action commit dates, and fails on a pin younger than fourteen days or an
unreadable date. For PyPI it checks every file's upload time, so a new wheel on an old version
cannot inherit that version's age. It does not establish when an action tag was published or
validate the contents of a dependency. Hash generation and review remain necessary. The audit
workflow reports separate check results; this repository's required `quality-gate` does not
aggregate them.

## Release workflow (the deploy key)

A release is pushed by a deploy key that bypasses the branch and tag rulesets, so the workflow
keeps that key away from dependency code. The release target is fixed once, before anything is
built. The frontend is then installed, rebuilt and tested in jobs that have a read-only token, a
checkout without persisted credentials and no secrets; the repository validation suite runs in a
second job with the same limits, because it starts `node` whenever `node` is on the path. The one
job that holds the key and the write token installs and runs no Node, pnpm, npm or frontend
dependency, refuses to continue unless its checkout is the exact commit both verifiers saw, and
proves the archive of the release commit before it pushes, moves the tag or advances `stable`.
The Python in that job installs from wheels only, into an environment it calls by path, and runs
no build script.

What it still runs beside the key: first-party Python from the verified tree (the release
scripts, the archived launcher and the validator), as the same operating-system user, with an empty
path and a throwaway home. That keeps Node out of reach and is not credential isolation. A change
that reaches `main` through the normal review and checks is the accepted trust boundary; the
workflow does not defend against a reviewed commit that is hostile. The release publishes the tree
that was verified, never a newer `main`, and a `stable` that has already moved forward is not moved
back. A re-run resumes only onto a release commit with one parent, committed by the release bot and
changing nothing but the manifests' version values, because a pull request can carry the release
title and version too; both verification jobs run on it again, and an older release published
after a newer one is not marked latest. Whether the ruleset bypass, the key handling of `actions/checkout` and the runner image behave
as described can only be shown by a real run.

The standalone `compass` binaries are built the same way: by four jobs with a read-only token, no
secrets and a checkout without persisted credentials, under an exactly pinned PyInstaller toolchain
installed from wheels only. The builders download Astral's python-build-standalone CPython 3.12.16
from release `20261201` over HTTPS. The release and pull request workflows each pin a SHA-256
digest per target and verify the download before extracting it. The built executable checks the
OpenSSL version it actually loads before packaging, and the archive smoke test repeats the check.
A third-party build dependency runs there, so what those jobs produce is
treated as data. It never reaches the job that holds the key. A separate job that holds only the
repository write token downloads the archives, checksums them and uploads them to the release,
and never unpacks or runs one. That job cannot push to `main` or move a tag.

Before publication, a separate job with read-only repository access uses GitHub Actions OIDC
and a short-lived Sigstore certificate to sign the SHA-256 digests of the four archives and
`checksums.txt`. Only that job can request the OIDC token and write GitHub Artifact Attestations.
It uses an ephemeral signing key. The uploader requires its own `checksums.txt` to match the
attested digest before it uploads any of the five files. The Homebrew job fetches the published
manifest over HTTPS and requires the digest reported by the uploader before it writes the formula.

To verify a downloaded archive, run `gh attestation verify <archive> --repo spacedock-dev/compass`,
with the archive's filename in place of `<archive>`. To verify the manifest, run
`gh attestation verify checksums.txt --repo spacedock-dev/compass`.
Check that the result names `.github/workflows/release.yml` as the signer workflow, or require that
workflow with `--signer-workflow spacedock-dev/compass/.github/workflows/release.yml`.
The default provenance predicate names the commit of the event that triggered the run. To find
the commit used to build the archives, open the matching run attempt and look for `target=` in
the **Resolve the release target** job log. The CLI build jobs check out that commit.

The SHA-256 manifest on its own detects download corruption. The attestation ties the same bytes
to a specific GitHub Actions run in this repository. A compromised workflow or build dependency
could still produce signed harmful bytes. The attestation is separate from operating-system code
signing, and the macOS binaries still carry no developer identity or notarization. The Sigstore
signing path used by GitHub Artifact Attestations uses classical ECDSA. ML-DSA is not available on
that signing path. [GitHub's verification guide](https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/use-artifact-attestations)

The resolve job uses its read-only token to check previously published assets. It streams the
checksum file over HTTPS after checking the API URL and asset ID against the release metadata.
The four expected SHA-256 lines cap the advertised size and the streamed body of the HTTP 200
response. The bearer header reaches curl through stdin, with the token removed from curl's
environment. Curl ignores local configuration and follows only HTTPS redirects, dropping
authorization when the origin changes.

The marketplace and Homebrew publish steps use their read-only job tokens to look up GitHub's
SSH host keys at `https://api.github.com/meta` before cloning. The bearer header reaches curl
through stdin with shell tracing disabled. This lookup requires HTTPS and TLS 1.2 or newer, ignores
curl configuration files, and stops on a redirect. It retries HTTP 403, 429, 5xx and transient
transport failures, with up to four eight-second attempts and waits of one, two and four seconds.
Local runs can use the same lookup anonymously. The helper requires one JSON document with a
nonempty `ssh_keys` array. It checks the format of every entry and verifies each key's SHA-256
fingerprint with `ssh-keygen` against the pins for Ed25519, ECDSA and RSA. A malformed or unpinned
key or a missing pinned algorithm stops publishing before any keys reach `known_hosts`. When GitHub
rotates a key, compare the fingerprint in GitHub Docs with the fingerprint of the live metadata key,
then update the corresponding pin through a reviewed pull request. OpenSSH uses strict host checking
to verify `github.com` against the checked keys. Homebrew's separate checksum download uses the
public release URL anonymously.

## Merge queue re-queue (the queue token)

When the merge queue removes a pull request because a check failed, a workflow puts it back once.
It runs on `pull_request_target`, which gives it a write token and secrets on an event a pull
request causes, so it runs nothing from the pull request. It checks out one script from the
default branch, skips forks, and passes the script only the pull request's number, node id and
head commit and GitHub's removal reason. Its token can read the pull request, comment on it and
read workflow runs. Enqueueing needs a second credential, `MERGE_QUEUE_TOKEN`, because an enqueue
made with the workflow's own token starts no merge queue checks. That secret sits in a job of its
own that checks out nothing and runs one `gh` command. It can push to unprotected branches of this
repository, so it should be a token limited to this repository alone. Without it, nothing is
re-queued. When that command fails, the job passes on only one of three fixed failure names, never
GitHub's reply, and a third job holding the workflow's own token corrects the pull request's
comment.

Since 2026-12-02 GitHub blocks `pull_request_target` in public repositories unless an Actions
policy allows it. This repository has one policy for it, under Settings, Actions, Policies. It
allows only `pull_request_target`, and only for `.github/workflows/requeue-after-ejection.yml`.
Every other workflow stays under GitHub's default. A new workflow on that event needs its own
reviewed entry in the policy, not a wider path.
