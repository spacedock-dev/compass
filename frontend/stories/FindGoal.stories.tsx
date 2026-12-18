import type { Meta, StoryObj } from '@storybook/react-vite';
import { useEffect, useState } from 'react';
import { expect, userEvent, waitFor, within } from 'storybook/test';
import { App } from '../src/App';
import {
  FIND_GOAL_CODEX_SETTINGS_REFUSED,
  FIND_GOAL_NOTHING,
  FIND_GOAL_REFUSED,
  FIND_GOAL_SETTINGS_REFUSED,
} from '../src/intent/sentences';
import { createRouter } from '../src/router/router';
import { fakeRouterEnvironment } from '../src/router/testing';
import { createShell } from '../src/shell/createShell';
import { createFakeClock, createFakeEnvironment } from '../src/transport/testing';
import { fakeBackend } from '../test/storage_backends';

/* "Find goal": the button beside the prompt list, the goal it finds with the prompts it quotes, and the answer when
   it finds nothing. Every request is counted, because the whole of the feature is that one press sends one and
   nothing else sends any. */

const SESSION_ROUTE = '#n=session:alpha%2Fapp:claude:s1';
const GOAL =
  'The upload client retries a dropped connection and resumes the upload, with the existing tests passing.';
const FIRST = 'Please add a retry to the upload client so a dropped connection resumes.';
const SECOND = 'Also make sure the existing tests still pass.';

const person = (id: string, at: number, ordinal: number, summary: string) => ({
  fact_id: id,
  type: 'user_message',
  by: 'person:me',
  summary,
  at,
  ordinal,
  source_session: { harness: 'claude', sid: 's1' },
  evidence: { source: 'transcript', confidence: 'exact' },
});

const FACTS = [
  person('f1', 1_760_000_100, 1, FIRST),
  {
    fact_id: 'a1',
    type: 'agent_message',
    by: 'agent',
    summary: 'Added the retry.',
    at: 1_760_000_200,
    ordinal: 2,
    source_session: { harness: 'claude', sid: 's1' },
    evidence: { source: 'transcript', confidence: 'exact' },
  },
  person('f2', 1_760_000_300, 3, SECOND),
];

const FOUND = {
  ok: true,
  produced: true,
  why: '',
  found: {
    goal: GOAL,
    found_at: 1_760_000_900,
    cites: [
      {
        fact_id: 'f1',
        ordinal: 1,
        at: 1_760_000_100,
        quotes: ['add a retry to the upload client', 'resume where it stopped'],
      },
      { fact_id: 'f2', ordinal: 3, at: 1_760_000_300, quotes: ['make sure the existing tests'] },
    ],
  },
  route: {
    provider: 'claude',
    label: 'Claude Code',
    model: 'm',
    harness: 'claude',
    vendor: 'Anthropic',
  },
};
const NOTHING = { ok: true, produced: false, found: null, why: 'none', route: FOUND.route };

const ROUTE = {
  consent_token: 'a'.repeat(64),
  provider: 'claude',
  harness: 'claude',
  destination: '',
  words_destination: 'api',
  label: 'Claude Code',
  model: 'm',
  disclosure: 'This sends your prompts to Claude Code.',
  disclosure_parts: ['Your prompts.'],
  tool_output: '',
};
const POLICY = {
  consent: true,
  off: false,
  reason: '',
  providers: { claude: true },
  words: { claude: true },
  tool_output: { claude: [] },
  used: 1,
  limit: 100,
};

const OTHER_GOAL = 'Ship the revised queue.';
const UNAVAILABLE = 'No reader is available on this machine.';

let finishFind: () => void;
interface Setup {
  readonly retryAfterPause?: boolean;
  readonly afterSave?: 'replaced' | 'lost' | 'unavailable';
  readonly session?: Record<string, unknown>;
  readonly policy?: Record<string, unknown>;
  readonly route?: Record<string, unknown>;
  readonly find?: () => Response | Promise<Response>;
  readonly staleFirstSave?: boolean;
}

declare global {
  interface Window {
    __findRequests?: { path: string; body: unknown }[];
  }
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

function Harness({ setup }: { readonly setup?: Setup }) {
  const [shell] = useState(() => {
    const clock = createFakeClock();
    const harness = String(setup?.session?.['harness'] ?? 'claude');
    const history = fakeRouterEnvironment(SESSION_ROUTE.replace('claude:s1', `${harness}:s1`));
    window.__findRequests = [];
    let saved = false;
    let paused = false;
    let findCount = 0;
    let saveCount = 0;
    return createShell({
      env: createFakeEnvironment({ clock }),
      router: createRouter(history.env),
      provider: () => fakeBackend(),
      events: { addEventListener: () => undefined, removeEventListener: () => undefined },
      search: '',
      doc: null,
      reducedMotion: () => true,
      fetch: async (url, init) => {
        if (init?.method === 'POST') {
          window.__findRequests?.push({
            path: url,
            body: typeof init.body === 'string' ? JSON.parse(init.body) : null,
          });
        }
        if (url.startsWith('/api/data')) {
          return json({
            generated: 1_760_001_000,
            annotate: true,
            annotate_cap: 240,
            annotate_goal_cap: 1000,
            reading_check: 'passed',
            intent_revision: 'r1',
            reading: paused
              ? { consent: false, off: true, reason: 'model-calls-paused' }
              : { ...POLICY, ...(setup?.policy ?? {}) },
            reading_routes: {
              [harness]:
                saved && setup?.afterSave === 'unavailable'
                  ? { provider: '', note: UNAVAILABLE }
                  : { ...ROUTE, harness, ...(setup?.route ?? {}) },
            },
            projects: [
              { project: 'alpha/app', project_key: '/repo/alpha', sessions: [`${harness}:s1`] },
            ],
            sessions: [
              {
                harness,
                sid: 's1',
                project: 'alpha/app',
                project_key: '/repo/alpha',
                title: 'Upload retry',
                state: 'idle',
                started_at: 1_760_000_000,
                last_event_at: 1_760_000_900,
                first_prompt: FIRST,
                first_prompt_at: 1_760_000_100,
                latest_prompt: SECOND,
                latest_prompt_at: 1_760_000_300,
                annotation_goal: saved ? (setup?.afterSave === 'replaced' ? OTHER_GOAL : GOAL) : '',
                annotation_goal_why: saved ? '' : 'No goal typed for this session.',
                annotation_lines_why: 'No expected outcome typed.',
                annotation_revision: saved ? (setup?.afterSave === 'replaced' ? 2 : 1) : 0,
                annotation_revision_count: saved ? (setup?.afterSave === 'replaced' ? 2 : 1) : 0,
                annotation_at: saved ? 1_760_000_950 : null,
                ...(saved ? { annotation_goal_saved_at: 1_760_000_950 } : {}),
                annotation_goal_source: '',
                annotation_goal_source_at: null,
                annotation_settled_through: null,
                reading_eligibility: { ok: true },
                ...(setup?.session ?? {}),
              },
            ],
          });
        }
        if (url.startsWith('/api/project-context')) {
          return json({
            semantic: { facts: FACTS },
            prompt_choices: [],
            sources: { work: { unavailable: [] } },
          });
        }
        if (url.startsWith('/api/session-record')) {
          return json({ state: 'ok', entries: [], next: null, reached_start: true });
        }
        if (url === '/api/annotate') {
          if (setup?.staleFirstSave && ++saveCount === 1) {
            return json({
              ok: true,
              persisted: false,
              outcome: 'refused',
              reason: { code: 'stale_found_goal' },
            });
          }
          saved = true;
          if (setup?.afterSave === 'lost') return new Response('');
          return json({
            ok: true,
            persisted: true,
            outcome: 'stored',
            revision: 1,
            saved_revision: 1,
          });
        }
        if (url === '/api/reading') {
          paused = false;
          return json({ ok: true, produced: false, reading: POLICY });
        }
        if (url === '/api/goal/find') {
          if (setup?.retryAfterPause) {
            if (++findCount === 1) {
              paused = true;
              return json({ ok: false, produced: false, reason: 'stopped-by-pause' }, 409);
            }
            await new Promise<void>((done) => {
              finishFind = done;
            });
            return json(NOTHING);
          }
          if (setup?.staleFirstSave) {
            return json({
              ...FOUND,
              route: { ...FOUND.route, harness },
              found: { ...FOUND.found, receipt: `find-${++findCount}`, hold_version: 'classified' },
            });
          }
          return (setup?.find ?? (() => json(FOUND)))();
        }
        if (url.startsWith('/api/annotations')) {
          return json({ annotations: [], intent_revision: 'r1' });
        }
        return json({});
      },
    });
  });
  useEffect(
    () => () => {
      shell.runtime.dispose();
      shell.display.dispose();
    },
    [shell],
  );
  return <App shell={shell} />;
}

const meta = {
  title: 'Intent/FindGoal',
  component: Harness,
  parameters: { layout: 'fullscreen' },
} satisfies Meta<typeof Harness>;

export default meta;
type Story = StoryObj<typeof meta>;

const intentCard = (canvas: HTMLElement) => within(canvas).findByRole('region', { name: 'Goal' });
const finds = () =>
  (window.__findRequests ?? []).filter((request) => request.path === '/api/goal/find');
const note = (card: HTMLElement) =>
  (card.querySelector('[data-next-find-goal-note]')?.textContent ?? '').trim();

/* The button sits beside "Use your prompt", is labelled for what it does, and sends nothing until it is pressed. */
export const TheButtonBesideThePromptList: Story = {
  play: async ({ canvasElement }) => {
    const card = await intentCard(canvasElement);
    const view = within(card);
    const button = await view.findByRole('button', { name: 'Find goal' });
    await expect(button).toBeVisible();
    await expect(button.title).toMatch(/Claude Code/);
    // Beside the prompt list, in the Goal field's heading row.
    const heading = button.closest('.next-cockpit-held-heading') as HTMLElement;
    await expect(within(heading).getByRole('button', { name: 'Use your prompt' })).toBeVisible();
    await expect(finds()).toEqual([]);
  },
};

/* A saved goal outranks anything found, so there is nothing to find: the button is not drawn. */
export const NoButtonOnceAGoalIsSaved: Story = {
  args: {
    setup: {
      session: {
        annotation_goal: 'Keep the parser small and pure',
        annotation_goal_why: '',
        annotation_revision: 1,
        annotation_revision_count: 1,
        annotation_at: 1_760_000_500,
        annotation_goal_saved_at: 1_760_000_500,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await intentCard(canvasElement);
    await userEvent.click(within(card).getByRole('button', { name: 'Edit goal' }));
    await within(card).findByRole('textbox', { name: 'Goal' });
    await expect(within(card).queryByRole('button', { name: 'Find goal' })).toBeNull();
  },
};

/* So does a /goal the session set, which is already the working goal. */
export const NoButtonWhereASlashGoalWasDetected: Story = {
  args: {
    setup: {
      session: {
        session_goal: {
          text: 'The findings file exists and every check passes',
          at: 1_760_000_300,
        },
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await intentCard(canvasElement);
    await within(card).findByRole('textbox', { name: 'Goal' });
    await expect(card.querySelector('[data-next-goal-detected]')).toHaveTextContent(
      'Goal detected',
    );
    await expect(within(card).queryByRole('button', { name: 'Find goal' })).toBeNull();
  },
};

/* One press, one request. The goal fills the box with the same mark a /goal has, the line says where it came from
   and when, and each prompt it quotes is cited by its entry number. */
export const AFoundGoalWithItsCitations: Story = {
  play: async ({ canvasElement }) => {
    const card = await intentCard(canvasElement);
    const view = within(card);
    await userEvent.click(await view.findByRole('button', { name: 'Find goal' }));
    await waitFor(() => expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(GOAL));
    await expect(finds()).toHaveLength(1);
    await expect(finds()[0]?.body).toEqual({
      harness: 'claude',
      sid: 's1',
      provider: 'claude',
      model: 'm',
      press: true,
      observer_model: 1,
    });
    await expect(card.querySelector('[data-next-goal-detected]')).toHaveTextContent(
      'Goal detected',
    );
    await expect(
      (card.querySelector('[data-next-cockpit-goal-source]')?.textContent ?? '').trim(),
    ).toMatch(/^Found in your prompts at \d\d:\d\d · not saved$/);
    const cites = [
      ...card.querySelectorAll<HTMLElement>('[data-next-found-cites] [data-next-cite]'),
    ];
    await expect(cites.map((cite) => cite.textContent)).toEqual(['[1]', '[3]']);
    await expect(
      [...card.querySelectorAll('[data-next-found-quote]')].map((quote) => quote.textContent),
    ).toEqual([
      '#1 “add a retry to the upload client” “resume where it stopped”',
      '#3 “make sure the existing tests”',
    ]);
    await expect(cites[0]?.getAttribute('aria-label')).toBe(
      'Show #1 in Activity log for the detected goal',
    );
    // Found, so there is nothing left to find until the reader changes the words.
    await expect(view.queryByRole('button', { name: 'Find goal' })).toBeNull();
  },
};

/* A found goal is the working goal, as a /goal is: Check progress is not refused over it, Undo has nothing to
   undo, and the press stores the found words as typed words and then reads, adopting nothing. */
export const AFoundGoalIsAnalyzedWithoutASaveFirst: Story = {
  play: async ({ canvasElement }) => {
    const card = await intentCard(canvasElement);
    const view = within(card);
    await userEvent.click(await view.findByRole('button', { name: 'Find goal' }));
    await waitFor(() => expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(GOAL));
    const analyze = (
      await within(canvasElement).findAllByRole('button', { name: 'Check progress' })
    )[0] as HTMLElement;
    await waitFor(() => expect(analyze).not.toHaveAttribute('aria-disabled', 'true'));
    await expect(analyze).not.toBeDisabled();
    await expect(canvasElement).not.toHaveTextContent('Save your intent, or undo your edit');
    const undo = view.getByRole('button', { name: /Undo changes/ });
    await expect(undo).toHaveAttribute('aria-disabled', 'true');
    await userEvent.click(analyze);
    await waitFor(() =>
      expect((window.__findRequests ?? []).some((r) => r.path === '/api/reading')).toBe(true),
    );
    const sent = window.__findRequests ?? [];
    const paths = sent
      .map((r) => r.path)
      .filter((path) => path === '/api/annotate' || path === '/api/reading');
    await expect(paths).toEqual(['/api/annotate', '/api/reading']);
    await expect(sent.find((r) => r.path === '/api/annotate')?.body).toMatchObject({ goal: GOAL });
    await expect(sent.find((r) => r.path === '/api/reading')?.body).toMatchObject({
      expected_revision: 1,
      consent_token: ROUTE.consent_token,
    });
    await expect(sent.find((r) => r.path === '/api/reading')?.body).not.toHaveProperty('adopt');
  },
};

async function stoppedAfterSave(canvas: HTMLElement, goal: string, message: string) {
  const view = within(await intentCard(canvas));
  await userEvent.click(await view.findByRole('button', { name: 'Find goal' }));
  await waitFor(() => expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(GOAL));
  const [check] = await within(canvas).findAllByRole('button', { name: 'Check progress' });
  if (!check) throw new Error('Missing Check progress');
  await userEvent.click(check);
  await waitFor(() => expect(canvas).toHaveTextContent(message));
  await expect(within(await intentCard(canvas)).getByText(goal)).toBeVisible();
  await expect(canvas).not.toHaveTextContent('Update and restart Compass');
  await expect((window.__findRequests ?? []).filter((r) => r.path === '/api/reading')).toHaveLength(
    0,
  );
}

const REVIEW_SAVED =
  'No check started. Review the saved goal before pressing Check progress again.';

export const ANewerGoalNeedsAnotherPress: Story = {
  args: { setup: { afterSave: 'replaced' } },
  play: async ({ canvasElement }) => stoppedAfterSave(canvasElement, OTHER_GOAL, REVIEW_SAVED),
};

export const ALostSaveReplyNeedsAnotherPress: Story = {
  args: { setup: { afterSave: 'lost' } },
  play: async ({ canvasElement }) => stoppedAfterSave(canvasElement, GOAL, REVIEW_SAVED),
};

export const TheGoalStaysSavedWhenTheReaderIsUnavailable: Story = {
  args: { setup: { afterSave: 'unavailable' } },
  play: async ({ canvasElement }) => stoppedAfterSave(canvasElement, GOAL, UNAVAILABLE),
};

export const AStaleFindCanBeRepeatedAndSaved: Story = {
  args: {
    setup: {
      session: { harness: 'codex', codex_hold_version: 'classified', codex_held_prompt_fields: [] },
      staleFirstSave: true,
    },
  },
  play: async ({ canvasElement }) => {
    const card = await intentCard(canvasElement);
    const view = within(card);
    await userEvent.click(await view.findByRole('button', { name: 'Find goal' }));
    await expect(await view.findByText('Goal detected')).toBeVisible();
    await userEvent.click(await view.findByRole('button', { name: /^Save/ }));
    const find = await view.findByRole('button', { name: 'Find goal' });
    await expect(
      view.getByText('That Find result expired before it could be saved.', { selector: 'small' }),
    ).toBeVisible();
    await expect(view.queryByText('Goal detected')).toBeNull();
    await userEvent.click(find);
    await expect(await view.findByText('Goal detected')).toBeVisible();
    await userEvent.click(await view.findByRole('button', { name: /^Save/ }));
    await waitFor(() => {
      expect(
        view.getAllByText(/^You wrote this · saved at /).some((el) => el.checkVisibility()),
      ).toBe(true);
    });
    await expect(view.queryByText('Goal detected')).toBeNull();
    await expect(view.queryByRole('button', { name: 'Find goal' })).toBeNull();
    const saves = (window.__findRequests ?? []).filter(({ path }) => path === '/api/annotate');
    await expect(saves.map(({ body }) => body)).toMatchObject([
      { goal: GOAL, found_goal: { receipt: 'find-1' } },
      { goal: GOAL, found_goal: { receipt: 'find-2' } },
    ]);
  },
};

/* Pressing a citation shows the prompt in place and "See in context of the session" opens Activity log at
   that entry, as a cited entry on the Drift card does. */
export const ACitationOpensTheEntryInFullActivity: Story = {
  play: async ({ canvasElement }) => {
    const card = await intentCard(canvasElement);
    await userEvent.click(await within(card).findByRole('button', { name: 'Find goal' }));
    const cite = await waitFor(() => {
      const node = card.querySelector<HTMLElement>('[data-next-found-cites] [data-next-cite="f2"]');
      expect(node).not.toBeNull();
      return node as HTMLElement;
    });
    await userEvent.click(cite);
    const shown = await waitFor(() => {
      const node = document.querySelector<HTMLElement>('[data-next-citation-card]');
      expect(node).not.toBeNull();
      return node as HTMLElement;
    });
    await userEvent.click(within(shown).getByText('See in context of the session'));
    await waitFor(() =>
      expect(document.activeElement).toBe(
        canvasElement.querySelector('[data-next-cockpit-work] [data-next-entry-id="f2"]'),
      ),
    );
    await expect(
      canvasElement
        .querySelector('[data-next-session-full-activity] .technical-details-trigger')
        ?.getAttribute('aria-expanded'),
    ).toBe('true');
  },
};

/* Editing the found words replaces them: the mark, the line and the citations go, and Find goal comes back. */
export const EditingAFoundGoalReplacesIt: Story = {
  play: async ({ canvasElement }) => {
    const card = await intentCard(canvasElement);
    const view = within(card);
    await userEvent.click(await view.findByRole('button', { name: 'Find goal' }));
    await waitFor(() => expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(GOAL));
    await userEvent.type(view.getByRole('textbox', { name: 'Goal' }), ' It is logged.');
    await expect(card.querySelector('[data-next-goal-detected]')).toBeNull();
    await expect(card.querySelector('[data-next-found-cites]')).toBeNull();
    await expect(
      (card.querySelector('[data-next-cockpit-goal-source]')?.textContent ?? '').trim(),
    ).toBe('Your edit of the goal found in your prompts · not saved');
    await expect(await view.findByRole('button', { name: 'Find goal' })).toBeVisible();
  },
};

/* Over a cleared /goal the note stays plain, and the source line under it names what the box holds: the found
   goal, then the reader's edit of it. */
export const AClearedGoalNoteSitsAboveTheSourceLineNamingAFoundGoal: Story = {
  args: {
    setup: { session: { session_goal: null, session_goal_cleared: { at: 1_760_000_450 } } },
  },
  play: async ({ canvasElement }) => {
    const card = await intentCard(canvasElement);
    const view = within(card);
    const ended = () => card.querySelector('[data-next-goal-ended]')?.textContent ?? '';
    const sourceLine = () =>
      card.querySelector('[data-next-cockpit-goal-source]')?.textContent ?? '';
    await expect(ended()).toMatch(/was cleared at [^;]*$/);
    await expect(sourceLine()).toBe('Drafted from your first prompt · not saved');
    await userEvent.click(await view.findByRole('button', { name: 'Find goal' }));
    await waitFor(() => expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(GOAL));
    await waitFor(() =>
      expect(sourceLine()).toMatch(/^Found in your prompts at \d\d:\d\d · not saved$/),
    );
    await expect(ended()).toMatch(/was cleared at [^;]*$/);
    await expect(
      card
        .querySelector('[data-next-goal-ended]')
        ?.compareDocumentPosition(card.querySelector('[data-next-cockpit-goal-source]') as Node),
    ).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    await userEvent.type(view.getByRole('textbox', { name: 'Goal' }), ' It is logged.');
    await waitFor(() =>
      expect(sourceLine()).toBe('Your edit of the goal found in your prompts · not saved'),
    );
    await expect(ended()).toMatch(/was cleared at [^;]*$/);
  },
};

/* When the prompts do not make the goal clear the press says so beside the button, and the field stays as it was:
   the first prompt Compass drafted from, untouched. */
export const NothingFound: Story = {
  args: { setup: { find: () => json(NOTHING) } },
  play: async ({ canvasElement }) => {
    const card = await intentCard(canvasElement);
    const view = within(card);
    const before = (view.getByRole('textbox', { name: 'Goal' }) as HTMLTextAreaElement).value;
    await userEvent.click(await view.findByRole('button', { name: 'Find goal' }));
    await waitFor(() => expect(note(card)).toBe(FIND_GOAL_NOTHING));
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(before);
    await expect(before).toBe(FIRST);
    await expect(card.querySelector('[data-next-goal-detected]')).toBeNull();
    await expect(view.getByRole('button', { name: 'Find goal' })).toBeVisible();
    await expect(finds()).toHaveLength(1);
  },
};

/* Claude Code settings the shared check refuses (a helper command, a login gateway, telemetry that logs prompts):
   the server starts nothing and charges nothing, and the note says so and where to look, never that the claude
   command could not be reached. */
export const ClaudeCodeSettingsStopTheSearch: Story = {
  args: {
    setup: {
      find: () =>
        json(
          { ok: false, produced: false, found: null, why: 'settings-refused', route: FOUND.route },
          503,
        ),
    },
  },
  play: async ({ canvasElement }) => {
    const card = await intentCard(canvasElement);
    const view = within(card);
    const before = (view.getByRole('textbox', { name: 'Goal' }) as HTMLTextAreaElement).value;
    await userEvent.click(await view.findByRole('button', { name: 'Find goal' }));
    await waitFor(() => expect(note(card)).toBe(FIND_GOAL_SETTINGS_REFUSED));
    await expect(note(card)).toBe(
      'Compass did not look for a goal, because your Claude Code settings could send your prompts somewhere Compass cannot name. Nothing was sent or charged. Check the Claude Code settings your organization manages (for example apiKeyHelper, a login gateway, or telemetry that logs prompts or replies) and the folder CLAUDE_CONFIG_DIR names. Claude Code also refuses readings while its managed-mcp.json file exists. The guide "When Claude Code settings stop a check" lists every cause.',
    );
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(before);
    await expect(card.querySelector('[data-next-goal-detected]')).toBeNull();
    await expect(finds()).toHaveLength(1);
  },
};

/* The same refusal on a Codex route (a Claude Code session read by Codex where `claude` is not on the PATH): the
   Codex lane refuses an unverified CODEX_HOME or a temp folder it cannot make private, so the note names those
   and never Claude Code's settings. */
export const CodexFolderStopsTheSearch: Story = {
  args: {
    setup: {
      route: { provider: 'codex', label: 'Codex', model: '' },
      policy: { providers: { codex: true }, words: { codex: true }, tool_output: { codex: [] } },
      find: () =>
        json(
          {
            ok: false,
            produced: false,
            found: null,
            why: 'settings-refused',
            route: { ...FOUND.route, provider: 'codex', label: 'Codex' },
          },
          503,
        ),
    },
  },
  play: async ({ canvasElement }) => {
    const card = await intentCard(canvasElement);
    const view = within(card);
    await userEvent.click(await view.findByRole('button', { name: 'Find goal' }));
    await waitFor(() => expect(note(card)).toBe(FIND_GOAL_CODEX_SETTINGS_REFUSED));
    await expect(note(card)).toBe(
      'Compass did not look for a goal, because it could not verify the Codex folder this call would sign in from, or could not make a private folder for it to run in. Nothing was sent or charged. Check that CODEX_HOME, if set, is a folder you own that only you can write to, and that your temporary folder is not inside your home folder.',
    );
    await expect(note(card)).not.toMatch(/Claude Code settings/);
    await expect(finds()[0]?.body).toMatchObject({ provider: 'codex' });
  },
};

/* Paused, it sends nothing and says why. */
export const PausedSendsNothingAndSaysSo: Story = {
  args: {
    setup: { policy: { consent: false, off: true, reason: 'model-calls-paused' } },
  },
  play: async ({ canvasElement }) => {
    const card = await intentCard(canvasElement);
    const view = within(card);
    await userEvent.click(await view.findByRole('button', { name: 'Find goal' }));
    await waitFor(() => expect(note(card)).toMatch(/paused/i));
    await expect(finds()).toEqual([]);
  },
};

export const TheReaderCanRetryFindGoalAfterResuming: Story = {
  args: {
    setup: { retryAfterPause: true },
  },
  play: async ({ canvasElement }) => {
    const card = await intentCard(canvasElement);
    const view = within(card);
    await userEvent.click(await view.findByRole('button', { name: 'Find goal' }));
    await waitFor(() =>
      expect(note(card)).toBe(
        'Pausing AI use stopped the search. After you resume AI use, press Find goal again.',
      ),
    );
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(FIRST);
    await expect(finds()).toHaveLength(1);
    const canvas = within(canvasElement);
    await userEvent.click(await canvas.findByRole('button', { name: 'Resume AI use' }));
    await expect(finds()).toHaveLength(1);
    await userEvent.click(await view.findByRole('button', { name: 'Find goal' }));
    try {
      await expect(await view.findByText('Finding…')).toBeVisible();
      await expect(note(card)).toBe('');
      await expect(finds()).toHaveLength(2);
    } finally {
      finishFind();
    }
    await waitFor(() => expect(note(card)).toBe(FIND_GOAL_NOTHING));
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(FIRST);
  },
};

function findError(status: number, reason: string, message: string): Story {
  return {
    args: { setup: { find: () => json({ ok: false, produced: false, reason }, status) } },
    play: async ({ canvasElement }) => {
      const card = await intentCard(canvasElement);
      const view = within(card);
      await userEvent.click(await view.findByRole('button', { name: 'Find goal' }));
      await waitFor(() => expect(note(card)).toBe(message));
      await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(FIRST);
    },
  };
}

export const TheReaderKnowsTheSearchMayStillBeRunning = findError(
  409,
  'unstopped-after-pause',
  'The search may still be running. Compass will ignore its reply.',
);
export const AnUnrelatedConflictDoesNotSayTheSearchStopped = findError(
  409,
  'other',
  FIND_GOAL_REFUSED,
);
export const AnUnrelatedStatusDoesNotSayTheSearchStopped = findError(
  503,
  'stopped-by-pause',
  FIND_GOAL_REFUSED,
);
export const AnUnrelatedStatusDoesNotSayTheSearchMayStillBeRunning = findError(
  503,
  'unstopped-after-pause',
  FIND_GOAL_REFUSED,
);
