# Contributing to Compass

Thanks for helping to improve Compass. This page is all you need for most changes. The
[guides](#guides-for-specific-changes) at the end cover particular kinds of work, so read one only
when your change needs it.

Compass is a local dashboard for coding agents. The product is the plugin in `compass/`: one skill,
and a Python server that uses only the standard library. The React page is built from `frontend/`.

## What every pull request needs

Maintainers may close a pull request that is missing any of these.

- [ ] One focused change, with a [conventional title](#commit-your-change) that describes it.
- [ ] Every commit [signed off and signed](#commit-your-change).
- [ ] A regression test for any behavior change, and the tests its issue asks for.
- [ ] The [focused checks](#before-you-open-a-pr) run and passing on your machine.
- [ ] Docs updated in the same pull request.
- [ ] No change to a version field. Releases own those.
- [ ] The [pull request template](.github/PULL_REQUEST_TEMPLATE.md) filled in, including what you ran.

AI tools are welcome. You are still responsible for reading, running and understanding what you
submit.

## Development setup

You need Python 3.12 or newer, `git`, the Node version in `.node-version` and the pnpm version in
`package.json`. Node and pnpm are only build tools; the shipped dashboard needs neither.

Fork the repository, then:

```bash
git clone https://github.com/<you>/compass.git compass
cd compass
python3 -m pip install --require-hashes -r requirements-release.txt -r requirements-dev.txt
pnpm install --frozen-lockfile
```

Keep both requirements files in that one command, because pip checks hashes for all of them or none.

Start the dashboard, then open `http://127.0.0.1:4553/`:

```bash
python3 compass/skills/compass/server.py --port 4553
```

On Windows, turn on Developer Mode and run `git config --global core.symlinks true` before you
clone. The skills under `.agents/skills/` are symlinks, and changing the setting later does not
repair an existing checkout.

On macOS, if you use many worktrees, add only this checkout's hidden `.claude/worktrees` folder to
Spotlight Privacy in System Settings. Spotlight won't index it, which keeps tests from slowing down.

## Make your change

1. Pick an [open issue](https://github.com/spacedock-dev/compass/issues), or
   [open one](https://github.com/spacedock-dev/compass/issues/new/choose) before starting anything large.
2. Create a branch from `main`.
3. Make the change and add a test that fails without it.

These rules apply everywhere:

- The Python runtime uses the standard library only and runs on Python 3.12.
- Compass only reads agents' session files. It never writes to them.
- The server listens on `127.0.0.1` by default.
- GitHub Actions are pinned to full commit SHAs, and container images to digests.
- Python packages are installed by hash. Never edit a hash by hand.
- Never commit a credential, a real session or a screenshot of one.

## Before you open a PR

Run the checks for the files you changed:

| You changed | Run |
|---|---|
| Python | `ruff check <files>`, `ruff format --check <files>`, `mypy`, and the tests for that module |
| Anything in `frontend/` | `pnpm lint`, `pnpm typecheck`, `pnpm test`, then `pnpm build` and commit its output |
| A component or view | The above, plus `pnpm build:storybook` and `pnpm test:stories` |
| Docs, skills or manifests | `python3 scripts/validate_plugins.py` |
| A workflow | `actionlint`, and the script tests |

Run one Python test module like this:

```bash
python3 -m unittest compass.skills.compass.tests.test_http_api   # dashboard
(cd scripts/tests && python3 -m unittest test_validate_plugins)  # scripts
```

To get CI's answer before you push, run `python3 scripts/pre_pr.py`. It picks the checks your
change can affect and names the ones it skips. [AGENTS.md](AGENTS.md#pre-pr-checks) has the full
list.

Then update any docs your change made wrong. If you use a coding agent, its `sync-docs` skill does
this pass.

## Commit your change

```bash
git commit -s -S -m "feat(skill): add new harness collector"
```

- `-s` adds the `Signed-off-by` line that certifies the
  [Developer Certificate of Origin](https://developercertificate.org/).
- `-S` signs the commit so GitHub can mark it Verified. GitHub explains
  [how to set up signing](https://docs.github.com/en/authentication/managing-commit-signature-verification).
- The message is `<type>(<scope>): <description>`. The type is `feat`, `fix`, `docs`, `refactor`,
  `test` or `chore`.

To fix the last commit, run `git commit --amend -s -S --no-edit`.

## Open the pull request

1. Push your branch and open a pull request against `main`.
2. Fill in the template. Say what you ran, and what you could not run.
3. Add `Closes #123` for each issue it closes, one per line.
4. Fix failing checks and resolve every review conversation.

A maintainer has to approve CI for a first-time contributor, so checks may not start at once.
`validate`, `version-guard` and `quality-gate` must pass. A maintainer then adds the pull request
to the merge queue, which tests it against the latest `main`, so you don't need to keep the branch
up to date.

## Guides for specific changes

| Your change | Read |
|---|---|
| The Python server or its tests | [Working on the dashboard server](docs/contributing/server.md) |
| The React page or a story | [Working on the frontend](docs/contributing/frontend.md) |
| Updating frontend packages | [Updating frontend packages](docs/contributing/frontend.md#updating-frontend-packages) |
| Support for another coding agent, or its quota | [Adding a harness](docs/contributing/harnesses.md) |
| Measuring or researching Compass | [Measurement scripts](docs/contributing/scripts.md) |
| Where something lives, or what CI runs | [AGENTS.md](AGENTS.md) |
| What must work on each tool and system | [COMPATIBILITY.md](COMPATIBILITY.md) |

Support for another coding agent is the contribution we most want.

## Releases

Maintainers release by pushing a tag, and the workflow updates every version field. Contributors
never change one. [Versioning and releases](AGENTS.md#versioning-and-releases) has the procedure.

## Getting help

Use the [issue templates](https://github.com/spacedock-dev/compass/issues/new/choose) for bugs and
ideas. Report a security problem privately, as [SECURITY.md](SECURITY.md) describes, and never in a
public issue.

This project follows the [Contributor Covenant](CODE_OF_CONDUCT.md). Contributions are licensed
under the [Apache License 2.0](LICENSE).
