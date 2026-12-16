const REPOSITORY = 'https://github.com/spacedock-dev/compass/blob';

/* The setup prompt tells the agent to read the guide for the running version and to fall back to main
   only when that address fails. A page cannot try an address first, so it pins the tag when the server
   reports a release version and uses main when it reports none. A source checkout of main reports the
   manifest's version, the last release, so between releases a guide added since then is missing at that
   tag; a released install is always consistent. */
const RELEASE = /^\d+\.\d+\.\d+$/;

export function docUrl(path: string, version?: string | null): string {
  const ref = version && RELEASE.test(version) ? `v${version}` : 'main';
  return `${REPOSITORY}/${ref}/${path}`;
}

/* What each Help card reads further. A guide owns how to set a feature up and a shipped reference file
   owns what it is and its limits, so a card names the one it needs and never SKILL.md. */
export const HELP_DOCS = {
  sessionStates: {
    label: 'What each state means',
    path: 'compass/skills/compass/reference/dashboard.md#session-states',
  },
  words: {
    label: 'Every word on the board',
    path: 'compass/skills/compass/reference/dashboard.md#words-on-the-board',
  },
  goals: {
    label: 'How goals and progress checks work',
    path: 'compass/skills/compass/reference/intent-and-drift.md#goals-and-progress-checks',
  },
  checkProgress: { label: 'Set up progress checks', path: 'docs/how-to/12-check-progress.md' },
  workMap: { label: 'Set up Work map', path: 'docs/how-to/17-work-map.md' },
  troubleshooting: { label: 'Fix a problem', path: 'docs/how-to/26-troubleshooting.md' },
} as const;
