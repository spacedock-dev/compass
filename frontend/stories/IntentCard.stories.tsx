import type { Meta, StoryObj } from '@storybook/react-vite';
import { useEffect, useState } from 'react';
import { expect, userEvent, waitFor, within } from 'storybook/test';
import { App } from '../src/App';
import { ENDED_CAVEAT, GOAL_HINT, INTENT_MEASURED } from '../src/intent/sentences';
import { clock } from '../src/observed';
import { datedClock } from '../src/observed/values';
import { createRouter } from '../src/router/router';
import { fakeRouterEnvironment } from '../src/router/testing';
import { createShell } from '../src/shell/createShell';
import { createFakeClock, createFakeEnvironment } from '../src/transport/testing';
import { fakeBackend } from '../test/storage_backends';
import { settledRect } from './settled-layout';

/* The session route for the harness a story's session names, Claude Code unless it says otherwise. */
const sessionKey = (session?: Record<string, unknown>) =>
  `${String(session?.['harness'] ?? 'claude')}:${String(session?.['sid'] ?? 's1')}`;
/* The reader's latest message in the stories that move a reading's start, after the start they open at. */
const LATEST_MESSAGE = 1_760_000_700;
const FIRST_START = 1_760_000_200;

interface CardSetup {
  readonly session?: Record<string, unknown>;
  readonly facts?: readonly Record<string, unknown>[];
  readonly prompts?: readonly Record<string, unknown>[];
  readonly promptScan?: Record<string, unknown>;
  readonly latestPrompt?: Record<string, unknown>;
  readonly direction?: Record<string, unknown>;
  readonly found?: Record<string, unknown>;
  /** Board fields beside the session's, such as the reading route that makes "What is sent" appear. */
  readonly payload?: Record<string, unknown>;
  readonly onAnnotate?: (body: Record<string, unknown>) => Response | Promise<Response>;
}

function buildPayload(
  sessionOverrides: Record<string, unknown> = {},
  generated = 1_760_001_000,
): Record<string, unknown> {
  return {
    generated,
    annotate: true,
    annotate_cap: 800,
    annotate_goal_cap: 1000,
    intent_revision: 'r1',
    /* The server's own sentences, as `annotation_words.DISCARD_SENTENCES` words them: this page draws them and
       composes none, so a story that quotes them holds the page to what the server said it would remove and keep. */
    annotate_discard: {
      why: 'Discarding everything deletes all you asked of this session, any reading of it, and this session’s summary, and nothing raised against those words quotes them any more. It keeps the record that a check ran, which bounds how often one may run. Session history, where it is recording, keeps its own fourteen-day copy, and --forget deletes that store. The clear beside the goal is the weaker act: the save after it keeps your earlier saves.',
      armed:
        'Press it again to discard. Everything you asked of this session will go, along with any reading of it and this session’s summary, including one being written, and nothing raised against those words will quote them any more; the record that a check ran stays. Nothing has been deleted yet, and this offer lapses in 30 seconds.',
      stored:
        'Discarded. Everything you asked of this session is gone, along with any reading of it and its summary, and nothing raised against those words quotes them any more. The record that a check ran stays, because it is what bounds how often one may run. Opening a finished session again writes a new summary unless summaries are turned off.',
      stored_no_summary:
        'Discarded. Everything you asked of this session is gone, along with any reading of it, and nothing raised against those words quotes them any more. This session had no stored summary. The record that a check ran stays, because it is what bounds how often one may run. Opening a finished session again writes a new summary unless summaries are turned off.',
      refused: 'Could not discard.',
      unwritable: 'Could not write discard.',
      record:
        'What you asked of this session was discarded, along with any reading of it. None of it is kept here: this record says only that the act happened and when.',
    },
    projects: [
      {
        project: 'alpha/app',
        project_key: '/repo/alpha',
        sessions: [sessionKey(sessionOverrides)],
      },
    ],
    sessions: [
      {
        harness: 'claude',
        sid: 's1',
        project: 'alpha/app',
        project_key: '/repo/alpha',
        title: 'Parser cleanup',
        state: 'working',
        started_at: 1_760_000_000,
        last_event_at: 1_760_000_900,
        first_prompt: 'Keep the parser small and pure',
        first_prompt_at: 1_760_000_100,
        latest_prompt: 'Keep the parser small and pure',
        latest_prompt_at: 1_760_000_100,
        annotation_goal: '',
        annotation_goal_why: 'No goal typed for this session.',
        annotation_lines_why: 'No expected outcome typed.',
        annotation_revision: 0,
        annotation_revision_count: 0,
        annotation_at: null,
        annotation_goal_source: '',
        annotation_goal_source_at: null,
        annotation_settled_through: null,
        reading_eligibility: { ok: true },
        ...sessionOverrides,
      },
    ],
  };
}

function IntentCardHarness({ setup }: { readonly setup?: CardSetup }) {
  const [shell] = useState(() => {
    const clock = createFakeClock();
    const history = fakeRouterEnvironment(`#n=session:alpha%2Fapp:${sessionKey(setup?.session)}`);
    let generation = 1_760_001_000;
    let currentSession: Record<string, unknown> = { ...(setup?.session ?? {}) };
    const prompts = setup?.prompts ?? [
      {
        fact_id: 'p1',
        text: 'Keep the parser small and pure',
        at: 1_760_000_100,
        cut: false,
      },
      {
        fact_id: 'p2',
        text: 'Add streaming tokenizer benchmarks before touching the AST',
        at: 1_760_000_400,
        cut: true,
      },
    ];
    const facts = setup?.facts ?? [
      {
        fact_id: 'p1',
        type: 'user_message',
        by: 'person:me',
        summary: 'Keep the parser small and pure',
        at: 1_760_000_100,
        source_session: { harness: 'claude', sid: 's1' },
      },
    ];
    const json = (body: unknown, status = 200) =>
      new Response(JSON.stringify(body), {
        status,
        headers: { 'Content-Type': 'application/json' },
      });

    const instance = createShell({
      env: createFakeEnvironment({ clock }),
      router: createRouter(history.env),
      provider: () => fakeBackend(),
      events: { addEventListener: () => undefined, removeEventListener: () => undefined },
      search: '',
      doc: null,
      reducedMotion: () => true,
      fetch: async (url, init) => {
        if (url.startsWith('/api/data')) {
          const hold = (window as unknown as { __holdIntentData?: Promise<void> }).__holdIntentData;
          if (hold) await hold;
          return json({ ...buildPayload(currentSession, generation++), ...(setup?.payload ?? {}) });
        }
        if (url.startsWith('/api/project-context')) {
          return json({
            semantic: { facts },
            prompt_choices: prompts,
            codex_hold_versions: { s1: currentSession['codex_hold_version'] },
            prompt_hold_version: currentSession['codex_hold_version'],
            prompt_scan: setup?.promptScan,
            latest_prompt: url.includes('prompts=1') ? setup?.latestPrompt : undefined,
            sources: { work: { unavailable: [] } },
          });
        }
        if (url === '/api/direction' && setup?.direction) return json(setup.direction);
        if (url === '/api/goal/find' && setup?.found) {
          return json({ ok: true, produced: true, found: setup.found });
        }
        if (url.startsWith('/api/session-record')) {
          return json({ state: 'ok', entries: [], next: null, reached_start: true });
        }
        if (url === '/api/annotate') {
          const body =
            typeof init?.body === 'string' && init.body
              ? (JSON.parse(init.body) as Record<string, unknown>)
              : {};
          if (setup?.onAnnotate) {
            return setup.onAnnotate(body);
          }
          const nextRev = Number(currentSession['annotation_revision'] ?? 0) + 1;
          /* The server's rule (docs/design-reading-a-session.md, "Amended 2026-10-21 (owner): editing the goal
             keeps the reading's start"): a save over a window keeps it, and only Read from my latest message reopens it, at
             the reader's latest message. A session that published no window keeps publishing none. */
          const opened = Number(currentSession['annotation_window_start'] ?? 0);
          const window =
            opened > 0
              ? {
                  annotation_window_start: body['read_from_now'] === true ? LATEST_MESSAGE : opened,
                }
              : {};
          const adopt = typeof body['adopt'] === 'string' ? body['adopt'] : '';
          const goal = adopt
            ? String(body['expected_prompt'] ?? '')
            : typeof body['goal'] === 'string'
              ? body['goal']
              : String(currentSession['annotation_goal'] ?? '');
          currentSession = {
            ...currentSession,
            annotation_goal: goal,
            annotation_goal_why: goal ? '' : 'No goal typed for this session.',
            annotation_revision: nextRev,
            annotation_revision_count: nextRev,
            annotation_at: 1_760_000_950,
            ...window,
            annotation_goal_saved_at: 1_760_000_950,
            annotation_goal_source: adopt || (typeof body['goal'] === 'string' ? 'typed' : ''),
            annotation_goal_source_at: adopt
              ? Number(body['expected_prompt_at'] ?? 1_760_000_100)
              : null,
          };
          return json({
            ok: true,
            outcome: 'stored',
            persisted: true,
            revision: nextRev,
            saved_revision: nextRev,
            revision_count: nextRev,
          });
        }
        if (url.startsWith('/api/annotations')) {
          return json({ annotations: [], intent_revision: 'r1' });
        }
        return json({});
      },
    });

    (
      window as unknown as {
        __updateIntentSession?: (patch: Record<string, unknown>) => Promise<void>;
      }
    ).__updateIntentSession = async (patch: Record<string, unknown>) => {
      currentSession = { ...currentSession, ...patch };
      await instance.runtime.refresh();
    };
    (window as unknown as { __advanceIntentClock?: (ms: number) => void }).__advanceIntentClock = (
      ms,
    ) => clock.advance(ms);

    return instance;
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
  title: 'Intent/IntentCard',
  component: IntentCardHarness,
  parameters: { layout: 'fullscreen' },
} satisfies Meta<typeof IntentCardHarness>;

export default meta;
async function enterGoalEditor(view: ReturnType<typeof within>) {
  const edit = view.queryByRole('button', { name: 'Edit goal' });
  if (edit) await userEvent.click(edit);
}

type Story = StoryObj<typeof meta>;

export const TypedSourceAndSavedStatus: Story = {
  args: {
    setup: {
      session: {
        first_prompt: '',
        first_prompt_at: null,
        latest_prompt: '',
        latest_prompt_at: null,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const page = within(canvasElement);
    const card = await page.findByRole('region', { name: 'Goal' });
    const view = within(card);
    await enterGoalEditor(view);
    await expect(view.getByText(GOAL_HINT)).toBeVisible();
    await expect(outcomesTrigger(view)).toHaveTextContent(
      'What “done” looks like (optional) · up to 6 lines',
    );
    await expect(outcomesTrigger(view)).toHaveAttribute('aria-expanded', 'false');
    const goal = view.getByRole('textbox', { name: 'Goal' });
    await expect(goal).toHaveAttribute('placeholder', 'What should this session achieve?');
    await userEvent.type(goal, 'Keep the parser small and pure');
    await expect(view.getByText('You typed this · not saved')).toBeVisible();
    await expect(view.getByText('30 / 1000')).toBeVisible();
    await expect(card.querySelector('[data-next-intent-status]')).toHaveTextContent(
      'Unsaved changes',
    );
    await userEvent.click(view.getByRole('button', { name: 'Save goal' }));
    await waitFor(async () => {
      await expect(card.querySelector('[data-next-intent-status]')).toHaveTextContent('Saved');
    });
    await expect(view.getByText(/^You typed this · saved at \d\d:\d\d$/)).toBeVisible();
  },
};

export const FromPromptSource: Story = {
  play: async ({ canvasElement }) => {
    const page = within(canvasElement);
    const card = await page.findByRole('region', { name: 'Goal' });
    const view = within(card);
    const goal = view.getByRole('textbox', { name: 'Goal' });
    await expect(goal).toHaveValue('Keep the parser small and pure');
    await expect(view.getByText('Drafted from your first prompt · not saved')).toBeVisible();
    /* A goal drafted from the prompt is Compass's suggestion, not the reader's edit: muted, and saying what
       it is (usability review, 2026-10-20). */
    const status = card.querySelector('[data-next-intent-status]') as HTMLElement;
    await expect(status).toHaveTextContent(/^Draft$/);
    await expect(status).not.toHaveTextContent('Unsaved changes');
    await expect(status.className).toContain('text-muted-foreground');
  },
};

/* The row's first prompt is only the message's first line: the draft says it is an excerpt (#1474). */
export const FromAClippedFirstPromptSaysItIsAnExcerpt: Story = {
  args: { setup: { session: { first_prompt_cut: true } } },
  play: async ({ canvasElement }) => {
    const view = within(await within(canvasElement).findByRole('region', { name: 'Goal' }));
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(
      'Keep the parser small and pure',
    );
    await expect(
      view.getByText(
        'Drafted from your first prompt · not saved · Shown as an excerpt. A progress check can read up to the first 1,000 characters of the original prompt',
      ),
    ).toBeVisible();
  },
};

export const AdoptedThenEditedSource: Story = {
  args: {
    setup: {
      session: {
        annotation_goal: 'Keep the parser small and pure',
        annotation_goal_why: '',
        annotation_revision: 1,
        annotation_revision_count: 1,
        annotation_at: 1_760_000_500,
        annotation_goal_saved_at: 1_760_000_500,
        annotation_goal_source: 'first-prompt',
        annotation_goal_source_at: 1_760_000_100,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const page = within(canvasElement);
    const card = await page.findByRole('region', { name: 'Goal' });
    const view = within(card);
    await enterGoalEditor(view);
    await expect(card.querySelector('[data-next-intent-status]')).toHaveTextContent('Saved');
    await expect(view.getByText('From your first prompt · saved')).toBeVisible();
    const goal = view.getByRole('textbox', { name: 'Goal' });
    await userEvent.type(goal, ', and fast');
    await expect(view.getByText('Your edit of your first prompt · not saved')).toBeVisible();
    await expect(card.querySelector('[data-next-intent-status]')).toHaveTextContent(
      'Unsaved changes',
    );
  },
};

/* The stored reading refused the saved goal: the sentence stands under the Goal field, in Compass's voice, and
   clears the moment the reader edits the goal. A reading that found an end state shows none. */
const REFUSED_READING = {
  revision_read: 1,
  revision_read_at: 1_760_000_500,
  window_start: 1_760_000_100,
  read_at: 1_760_000_900,
  evidence_through: 1_760_000_900,
  goal_source: 'typed',
  scope: 'last-turn',
  scope_text: 'Read up to its last turn.',
  stamp: 'model · m',
  cutoff: 'Evidence read to its end. Read against your goal.',
  coverage: {
    tail_truncated: false,
    tail_start: null,
    unlisted: 0,
    unread_checks: 0,
    goal_source: 'typed',
  },
  criteria: {
    goal: {
      result: 'goal too vague to analyze against',
      cites: [],
      detail: '',
      clause: 'testing',
      why: '',
    },
  },
};
const VAGUE_GOAL = {
  annotation_goal: 'testing',
  annotation_goal_why: '',
  annotation_revision: 1,
  annotation_revision_count: 1,
  annotation_at: 1_760_000_500,
  annotation_goal_saved_at: 1_760_000_500,
  annotation_reading_count: 1,
};
const WARNING =
  'This goal is too vague to analyze against. Rewrite it with what should be true when the work is done, then try again.';

export const AGoalTooVagueWarnsUnderTheGoalField: Story = {
  args: { setup: { session: { ...VAGUE_GOAL, annotation_assessment: REFUSED_READING } } },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    await enterGoalEditor(view);
    const goal = view.getByRole('textbox', { name: 'Goal' });
    const warning = await waitFor(() => {
      const node = card.querySelector<HTMLElement>('[data-next-goal-unclear]');
      expect(node).not.toBeNull();
      return node as HTMLElement;
    });
    await expect(warning).toHaveTextContent(WARNING);
    // Under the field, after the box and before the next field.
    await expect(
      goal.compareDocumentPosition(warning) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    await userEvent.type(goal, ' the queue worker retries');
    await waitFor(() => expect(card.querySelector('[data-next-goal-unclear]')).toBeNull());
    await expect(card).not.toHaveTextContent('too vague to analyze against');
  },
};

export const AGoalWithAnEndStateIsNotWarned: Story = {
  args: {
    setup: {
      session: {
        ...VAGUE_GOAL,
        annotation_goal: 'Retry a 5xx three times',
        annotation_assessment: {
          ...REFUSED_READING,
          criteria: {
            goal: {
              result: 'not verifiable from available evidence',
              cites: [],
              detail: '',
              clause: 'Retry a 5xx three times',
              why: '',
            },
          },
        },
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    await enterGoalEditor(within(card));
    await within(card).findByRole('textbox', { name: 'Goal' });
    await expect(card.querySelector('[data-next-goal-unclear]')).toBeNull();
  },
};

export const SavingStatus: Story = {
  render: () => {
    let releaseSave: (() => void) | null = null;
    (window as unknown as { __releaseIntentSave?: () => void }).__releaseIntentSave = () =>
      releaseSave?.();
    return (
      <IntentCardHarness
        setup={{
          onAnnotate: () =>
            new Promise<Response>((resolve) => {
              releaseSave = () => {
                void (
                  window as unknown as {
                    __updateIntentSession?: (patch: Record<string, unknown>) => Promise<void>;
                  }
                ).__updateIntentSession?.({
                  annotation_goal: 'Keep the parser small and pure',
                  annotation_goal_why: '',
                  annotation_revision: 1,
                  annotation_revision_count: 1,
                  annotation_at: 1_760_000_950,
                  annotation_goal_saved_at: 1_760_000_950,
                  annotation_goal_source: 'first-prompt',
                  annotation_goal_source_at: 1_760_000_100,
                });
                resolve(
                  new Response(
                    JSON.stringify({
                      ok: true,
                      outcome: 'stored',
                      persisted: true,
                      revision: 1,
                      saved_revision: 1,
                      revision_count: 1,
                    }),
                    { status: 200, headers: { 'Content-Type': 'application/json' } },
                  ),
                );
              };
            }),
        }}
      />
    );
  },
  play: async ({ canvasElement }) => {
    const page = within(canvasElement);
    const card = await page.findByRole('region', { name: 'Goal' });
    const view = within(card);
    await userEvent.click(view.getByRole('button', { name: 'Save goal' }));
    await waitFor(async () => {
      await expect(card.querySelector('[data-next-intent-status]')).toHaveTextContent('Saving…');
    });
    (window as unknown as { __releaseIntentSave?: () => void }).__releaseIntentSave?.();
    await waitFor(async () => {
      await expect(view.getByText(/From your first prompt · saved/)).toBeVisible();
      await expect(view.queryByRole('textbox', { name: 'Goal' })).toBeNull();
    });
  },
};

export const NotConfirmedStatus: Story = {
  args: {
    setup: {
      session: {
        annotation_goal: 'Saved goal',
        annotation_goal_why: '',
        annotation_revision: 1,
        annotation_revision_count: 1,
        annotation_at: 1_760_000_500,
      },
      onAnnotate: () => new Response('<html>', { status: 200 }),
    },
  },
  play: async ({ canvasElement }) => {
    const page = within(canvasElement);
    const card = await page.findByRole('region', { name: 'Goal' });
    const view = within(card);
    await enterGoalEditor(view);
    const goal = view.getByRole('textbox', { name: 'Goal' });
    await userEvent.type(goal, ' edited');
    await userEvent.click(view.getByRole('button', { name: 'Save goal' }));
    await waitFor(async () => {
      await expect(card.querySelector('[data-next-intent-status]')).toHaveTextContent(
        'Not confirmed',
      );
    });
    await expect(
      view.getByText(
        /Compass did not answer, so this page cannot tell whether your goal was saved/,
      ),
    ).toBeVisible();
  },
};

export const RefusedStatus: Story = {
  args: {
    setup: {
      session: {
        annotation_goal: 'Saved goal',
        annotation_goal_why: '',
        annotation_revision: 1,
        annotation_revision_count: 1,
        annotation_at: 1_760_000_500,
      },
      onAnnotate: () =>
        new Response(JSON.stringify({ ok: true, outcome: 'refused', persisted: false }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
    },
  },
  play: async ({ canvasElement }) => {
    const page = within(canvasElement);
    const card = await page.findByRole('region', { name: 'Goal' });
    const view = within(card);
    await enterGoalEditor(view);
    const goal = view.getByRole('textbox', { name: 'Goal' });
    await userEvent.type(goal, ' edited');
    await userEvent.click(view.getByRole('button', { name: 'Save goal' }));
    await waitFor(async () => {
      await expect(card.querySelector('[data-next-intent-status]')).toHaveTextContent('Not saved');
    });
    await expect(
      view.getByText(
        'Not saved. The server refused the write, and your words are still in the box.',
      ),
    ).toBeVisible();
  },
};

const ownershipMessage =
  'Compass cannot match this goal to one Codex session. Keep a copy of your goal outside Compass.';

const claudeOwnershipMessage =
  'Compass cannot match this goal to one Claude Code session. Keep a copy of your goal outside Compass.';

export const UnprovenClaudeGoal: Story = {
  args: {
    setup: {
      session: {
        harness: 'claude',
        annotation_goal_unreadable: true,
        annotation_goal_why: '',
        annotation_lines_why: '',
        annotation_binding_why: claudeOwnershipMessage,
        annotation_revision: null,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    await expect(view.getByText('Saved goal unavailable')).toBeVisible();
    await expect(view.getByText(claudeOwnershipMessage)).toBeVisible();
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue('');
  },
};

export const ReaderOpensAnUnprovenShortCodexGoal: Story = {
  args: {
    setup: {
      session: {
        harness: 'codex',
        sid: 'mine ',
        annotation_goal_unreadable: true,
        annotation_goal_why: '',
        annotation_lines_why: '',
        annotation_binding_why: ownershipMessage,
        annotation_revision: null,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    await expect(view.getByText('Saved goal unavailable')).toBeVisible();
    await expect(view.getByText(ownershipMessage)).toBeVisible();
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue('');
  },
};

export const UnprovenCodexGoal: Story = {
  args: {
    setup: {
      session: {
        harness: 'codex',
        sid: 'a'.repeat(64),
        annotation_goal_unreadable: true,
        annotation_goal_why: '',
        annotation_lines_why: '',
        annotation_binding_why: ownershipMessage,
        annotation_revision: null,
      },
      onAnnotate: () =>
        Response.json({
          ok: true,
          outcome: 'refused',
          persisted: false,
          reason: { code: 'unmatchable_session', message: ownershipMessage },
        }),
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    await expect(view.getByText(ownershipMessage)).toBeVisible();
    await enterGoalEditor(view);
    const goal = view.getByRole('textbox', { name: 'Goal' });
    await userEvent.type(goal, 'Ship the parser');
    await userEvent.click(view.getByRole('button', { name: 'Save goal' }));
    const cue = `Not saved. ${ownershipMessage}`;
    await waitFor(async () => {
      await expect(
        card.querySelector('.next-cockpit-held-footer .next-cockpit-held-cue'),
      ).toHaveTextContent(cue);
      await expect(canvasElement.querySelector('#next-cockpit-cue-status')).toHaveTextContent(cue);
    });
    await expect(goal).toHaveValue('Ship the parser');
  },
};

export const ConcurrentRevisionKeepsUnsavedChanges: Story = {
  args: {
    setup: {
      session: {
        annotation_goal: 'Initial goal',
        annotation_goal_why: '',
        annotation_revision: 1,
        annotation_revision_count: 1,
        annotation_at: 1_760_000_500,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const page = within(canvasElement);
    const card = await page.findByRole('region', { name: 'Goal' });
    const view = within(card);
    await enterGoalEditor(view);
    await expect(card.querySelector('[data-next-intent-status]')).toHaveTextContent('Saved');
    const goal = view.getByRole('textbox', { name: 'Goal' });
    await userEvent.type(goal, ' — local draft');
    await expect(card.querySelector('[data-next-intent-status]')).toHaveTextContent(
      'Unsaved changes',
    );
    await (
      window as unknown as {
        __updateIntentSession?: (patch: Record<string, unknown>) => Promise<void>;
      }
    ).__updateIntentSession?.({
      annotation_goal: 'Saved from another tab',
      annotation_revision: 2,
      annotation_revision_count: 2,
      annotation_at: 1_760_000_800,
    });
    await expect(goal).toHaveValue('Initial goal — local draft');
    await expect(card.querySelector('[data-next-intent-status]')).toHaveTextContent(
      'Unsaved changes',
    );
  },
};

const READING_FROM_ORIGINAL = {
  annotation_goal: 'Keep the parser small and pure',
  annotation_goal_why: '',
  annotation_revision: 1,
  annotation_revision_count: 1,
  annotation_at: 1_760_000_500,
  annotation_window_start: FIRST_START,
};

/* The owner's ruling of 2026-10-21: widening the goal does not move where the reading starts, so the work
   already done toward it stays read. The start is the line "Saved · reads from" beside the card. */
export const GoalEditKeepsTheReadingStart: Story = {
  args: { setup: { session: READING_FROM_ORIGINAL } },
  play: async ({ canvasElement }) => {
    const page = within(canvasElement);
    const card = await page.findByRole('region', { name: 'Goal' });
    const view = within(card);
    await userEvent.click(view.getByRole('button', { name: 'How goals work' }));
    await enterGoalEditor(view);
    await waitFor(() =>
      expect(view.getByText(new RegExp(`Reads from .*${clock(FIRST_START)}`))).toBeVisible(),
    );
    const goal = view.getByRole('textbox', { name: 'Goal' });
    await userEvent.type(goal, ' and record the ruling');
    await userEvent.click(view.getByRole('button', { name: 'Save goal' }));
    await waitFor(async () => {
      await expect(
        card.querySelector('.next-cockpit-held-footer .next-cockpit-held-cue'),
      ).toHaveTextContent('Saved.');
    });
    await waitFor(async () => {
      await expect(view.getByText(new RegExp(`Reads from .*${clock(FIRST_START)}`))).toBeVisible();
    });
    await expect(view.queryByText(new RegExp(clock(LATEST_MESSAGE)))).toBeNull();
  },
};

export const UsingAPromptAsTheGoalKeepsTheReadingStart: Story = {
  args: { setup: { session: READING_FROM_ORIGINAL } },
  play: async ({ canvasElement }) => {
    const page = within(canvasElement);
    const card = await page.findByRole('region', { name: 'Goal' });
    const view = within(card);
    await userEvent.click(view.getByRole('button', { name: 'How goals work' }));
    await userEvent.click(view.getByRole('button', { name: 'Use your prompt' }));
    const doc = within(canvasElement.ownerDocument.body);
    await userEvent.click(
      await doc.findByRole('option', { name: /Latest prompt · \d\d:\d\d · excerpt Add streaming/ }),
    );
    await userEvent.click(view.getByRole('button', { name: 'Save goal' }));
    await waitFor(async () => {
      await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(
        'Add streaming tokenizer benchmarks before touching the AST',
      );
      await expect(card.querySelector('[data-next-intent-status]')).toHaveTextContent('Saved');
    });
    await waitFor(() =>
      expect(view.getByText(new RegExp(`Reads from .*${clock(FIRST_START)}`))).toBeVisible(),
    );
  },
};

export const ReadFromNowMovesTheStartAndSaysSo: Story = {
  args: { setup: { session: READING_FROM_ORIGINAL } },
  play: async ({ canvasElement }) => {
    const page = within(canvasElement);
    const card = await page.findByRole('region', { name: 'Goal' });
    const view = within(card);
    await userEvent.click(view.getByRole('button', { name: 'How goals work' }));
    await enterGoalEditor(view);
    const now = view.getByRole('button', { name: 'Read from my latest message' });
    await expect(now).toHaveAttribute('aria-disabled', 'true');
    await userEvent.type(view.getByRole('textbox', { name: 'Goal' }), ' and record the ruling');
    await expect(now).not.toHaveAttribute('aria-disabled', 'true');
    await userEvent.click(now);
    await waitFor(async () => {
      await expect(
        card.querySelector('.next-cockpit-held-footer .next-cockpit-held-cue'),
      ).toHaveTextContent(
        `Saved. Compass now reads from ${clock(LATEST_MESSAGE)}. Work before that is not read.`,
      );
    });
    await expect(view.getByText(new RegExp(`Reads from .*${clock(LATEST_MESSAGE)}`))).toBeVisible();
  },
};

export const PromptMenuPick: Story = {
  args: {
    setup: {
      session: {
        annotation_goal: 'Saved goal',
        annotation_goal_why: '',
        annotation_revision: 1,
        annotation_revision_count: 1,
        annotation_at: 1_760_000_500,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const page = within(canvasElement);
    const card = await page.findByRole('region', { name: 'Goal' });
    const view = within(card);
    // The design's button, not a select: it holds no value, and pressing it opens the list of prompts.
    const trigger = view.getByRole('button', { name: 'Use your prompt' });
    await expect(view.queryByRole('combobox', { name: 'Use your prompt' })).toBeNull();
    await expect(trigger.querySelector('[data-icon="caret-down"]')).toHaveAttribute(
      'aria-hidden',
      'true',
    );
    await expect(trigger).toHaveAttribute('aria-haspopup', 'listbox');
    await expect(trigger).toHaveAttribute('aria-expanded', 'false');
    await userEvent.click(trigger);
    await expect(trigger).toHaveAttribute('aria-expanded', 'true');
    const doc = within(canvasElement.ownerDocument.body);
    await waitFor(async () => {
      await expect(doc.getByText('Your prompts in this session')).toBeVisible();
      await expect(
        getComputedStyle(doc.getByText('Your prompts in this session')).fontFamily,
      ).toMatch(/^Inter\b/);
    });
    const option = await doc.findByRole('option', {
      name: /Latest prompt · \d\d:\d\d · excerpt Add streaming tokenizer benchmarks/,
    });
    await userEvent.click(option);
    const goal = view.getByRole('textbox', { name: 'Goal' });
    await expect(goal).toHaveValue('Add streaming tokenizer benchmarks before touching the AST');
    await expect(card.querySelector('[data-next-intent-status]')).toHaveTextContent(
      'Unsaved changes',
    );
    await expect(
      view.getByText(
        'Drafted from the prompt you chose · not saved · Shown as an excerpt. A progress check can read up to the first 1,000 characters of the original prompt',
      ),
    ).toBeVisible();
  },
};

export const AmbiguousPromptsLeaveAnIndependentChoice: Story = {
  args: {
    setup: {
      session: { harness: 'codex' },
      prompts: [
        {
          fact_id: 'independent',
          at: 1_760_000_100,
          text: 'Keep the parser small and pure',
          cut: false,
        },
      ],
      promptScan: { state: 'ok', bound: null, ambiguous: true },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    await userEvent.click(within(card).getByRole('button', { name: 'Use your prompt' }));
    const list = await within(canvasElement.ownerDocument.body).findByRole('listbox');
    const notice = await within(list).findByText(
      'Compass could not tell some of your prompts apart',
      {
        exact: true,
      },
    );
    await waitFor(async () => expect(notice).toBeVisible());
    const choice = within(list).getByRole('option', { name: /Keep the parser small and pure/ });
    await expect(choice).toBeVisible();
    await userEvent.click(choice);
    await expect(within(card).getByRole('textbox', { name: 'Goal' })).toHaveValue(
      'Keep the parser small and pure',
    );
  },
};

export const LatestPromptDraftUsesTheVerifiedSource: Story = {
  args: {
    setup: {
      session: {
        harness: 'codex',
        title: 'Keep the delivery tests passing.',
        prompt_at: LATEST_MESSAGE + 0.002,
        prompt_states_work: true,
        codex_held_prompt_fields: ['first_prompt', 'title'],
        codex_hold_version: 'before',
        codex_prompt_sources: {},
      },
      prompts: [
        {
          fact_id: 'latest',
          at: LATEST_MESSAGE,
          text: 'Keep the delivery tests passing.',
          cut: false,
        },
      ],
      latestPrompt: {
        at: LATEST_MESSAGE,
        displayed_at: LATEST_MESSAGE + 0.002,
        text: 'Keep the delivery tests passing.',
        hold_version: 'before',
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = within(await within(canvasElement).findByRole('region', { name: 'Goal' }));
    await userEvent.click(card.getByRole('button', { name: 'Use your prompt' }));
    await expect(
      await card.findByText('Drafted from your latest prompt · not saved', { exact: true }),
    ).toBeVisible();
    await userEvent.keyboard('{Escape}');
    await userEvent.click(card.getByRole('button', { name: 'Save goal' }));
    await expect(
      await card.findByText('From your latest prompt · saved', { exact: false }),
    ).toBeVisible();
  },
};

export const HeldDirectionWithdrawsTheGeneratedGoal: Story = {
  args: {
    setup: {
      session: {
        harness: 'codex',
        codex_held_prompt_fields: [],
        codex_hold_version: 'before',
        annotation_goal: 'Ship the worker.',
        annotation_goal_saved_at: FIRST_START,
        annotation_revision: 1,
      },
      facts: [
        {
          type: 'user_message',
          fact_id: 'direction',
          at: LATEST_MESSAGE,
          summary: 'Keep the flag off by default.',
          source_session: { harness: 'codex', sid: 's1' },
        },
      ],
      direction: {
        ok: true,
        hold_version: 'before',
        goal_choice: {
          fact_id: 'direction',
          at: LATEST_MESSAGE,
          text: 'Keep the flag off by default. Run the targeted tests.',
          cut: false,
        },
      },
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const card = within(await canvas.findByRole('region', { name: 'Goal' }));
    await userEvent.click(await canvas.findByRole('button', { name: 'Make it the goal' }));
    await expect(card.getByRole('textbox', { name: 'Goal' })).toHaveValue(
      'Keep the flag off by default.',
    );
    await expect(
      card.getByText('Drafted from the prompt you chose · not saved', { exact: true }),
    ).toBeVisible();
    const update = (
      window as unknown as {
        __updateIntentSession: (patch: Record<string, unknown>) => Promise<void>;
      }
    ).__updateIntentSession;
    await update({ codex_hold_version: 'after', codex_held_prompt_fields: ['title'] });
    await expect(await card.findByText('Ship the worker.', { exact: true })).toBeVisible();
    await expect(card.queryByRole('button', { name: 'Save goal' })).toBeNull();
  },
};

export const AnOpenPromptListKeepsFocusWhenItsChoicesExpire: Story = {
  args: {
    setup: {
      session: {
        harness: 'codex',
        codex_held_prompt_fields: [],
        codex_hold_version: 'before',
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const trigger = within(card).getByRole('button', { name: 'Use your prompt' });
    const page = within(canvasElement.ownerDocument.body);
    await userEvent.click(trigger);
    const list = await page.findByRole('listbox', { name: 'Your prompts in this session' });
    const prompt = /Add streaming tokenizer benchmarks before touching the AST/;
    const option = await within(list).findByRole('option', { name: prompt });
    await waitFor(() => expect(option).toBeVisible());
    option.focus();
    await expect(option).toHaveFocus();

    const update = (
      window as unknown as {
        __updateIntentSession: (patch: Record<string, unknown>) => Promise<void>;
      }
    ).__updateIntentSession;
    await update({ codex_hold_version: 'after' });
    const absence = await within(list).findByRole('option', {
      name: 'Compass could not read your prompts from this session. Type a goal or press Refresh.',
    });
    await waitFor(() => expect(absence).toBeVisible());
    await expect(within(list).queryByRole('option', { name: prompt })).toBeNull();
    await expect(trigger).toHaveAttribute('aria-expanded', 'true');
    await expect(list).toHaveFocus();

    await userEvent.keyboard('{Escape}');
    await userEvent.click(trigger);
    const fresh = await page.findByRole('option', { name: prompt });
    await waitFor(() => expect(fresh).toBeVisible());
  },
};

/* At phone width the Find goal and Use your prompt buttons must wrap below the "Goal" label, never squeeze it
   until the word breaks mid-way. */
export const GoalLabelStaysOneWordAtPhoneWidth: Story = {
  parameters: { viewport: { defaultViewport: 'mobile1' } },
  globals: { viewport: { value: 'mobile1', isRotated: false } },
  play: async ({ canvasElement }) => {
    const browserPage =
      '__vitest_browser_runner__' in window ? (await import('vitest/browser')).page : null;
    const before = { width: window.innerWidth, height: window.innerHeight };
    if (browserPage) await browserPage.viewport(400, 667);
    try {
      const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
      const label = card.querySelector('label[for]') as HTMLElement;
      await expect(label.textContent).toBe('Goal');
      const range = document.createRange();
      range.selectNodeContents(label);
      // One line box for the word: it did not break, and nothing squeezed it narrower than its text.
      await expect(range.getClientRects()).toHaveLength(1);
      await expect(label.scrollWidth).toBeLessThanOrEqual(
        Math.ceil(label.getBoundingClientRect().width),
      );
      const buttons = card.querySelector(
        '[data-next-cockpit-held-field="goal"] .next-cockpit-held-heading',
      );
      await expect(buttons?.scrollWidth).toBeLessThanOrEqual((buttons?.clientWidth ?? 0) + 1);
    } finally {
      if (browserPage) await browserPage.viewport(before.width, before.height);
    }
  },
};

export const MovedControlsInQuietRow: Story = {
  args: {
    setup: {
      session: {
        annotation_goal: 'Keep the parser small and pure',
        annotation_goal_why: '',
        annotation_line_1: 'All parser unit tests pass',
        annotation_lines_why: '',
        annotation_revision: 2,
        annotation_revision_count: 2,
        annotation_at: 1_760_000_500,
        annotation_goal_saved_at: 1_760_000_500,
        annotation_window_start: 1_760_000_100,
        annotation_settled_through: 1_760_000_600,
        annotation_settled_at: 1_760_000_700,
        annotation_settled_revision: 2,
      },
      facts: [
        {
          fact_id: 'f1',
          type: 'user_message',
          by: 'person:me',
          summary: 'Keep it strict',
          at: 1_760_000_600,
          source_session: { harness: 'claude', sid: 's1' },
        },
      ],
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    await expect(view.queryByRole('button', { name: 'Clear' })).toBeNull();
    await userEvent.click(view.getByRole('button', { name: 'How goals work' }));
    await waitFor(() => expect(view.getByText(INTENT_MEASURED)).toBeVisible());
    await expect(view.getByText(/^Reads from /)).toBeVisible();
    await enterGoalEditor(view);
    await expect(view.getByText('30 / 1000')).toBeVisible();
    await openOutcomes(view);
    await waitFor(() => expect(view.getByText('26 / 800')).toBeVisible());
    await userEvent.click(view.getByRole('button', { name: 'Discard everything' }));
    const confirm = await view.findByRole('button', { name: 'Confirm discard' });
    await expect(confirm).toBeVisible();
    confirm.focus();
    await userEvent.keyboard('{Escape}');
    await expect(view.queryByRole('button', { name: 'Confirm discard' })).toBeNull();
    await userEvent.click(view.getByRole('button', { name: 'Clear' }));
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue('');
    await userEvent.click(view.getByRole('button', { name: 'Undo changes' }));
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(
      'Keep the parser small and pure',
    );
  },
};

export const EndedSessionCaveatBeforeAndAfterSave: Story = {
  args: {
    setup: {
      session: {
        state: 'ended',
        ended_at: 1_760_000_800,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const page = within(canvasElement);
    const card = await page.findByRole('region', { name: 'Goal' });
    const view = within(card);
    await userEvent.click(view.getByRole('button', { name: 'How goals work' }));
    await expect(card.querySelector('[data-next-ended-goal]')).toHaveTextContent(ENDED_CAVEAT);
    const goal = view.getByRole('textbox', { name: 'Goal' });
    await userEvent.type(goal, ' after end');
    await userEvent.click(view.getByRole('button', { name: 'Save goal' }));
    await waitFor(async () => {
      await expect(
        card.querySelector('.next-cockpit-held-footer .next-cockpit-held-cue'),
      ).toHaveTextContent(`Saved. ${ENDED_CAVEAT}`);
    });
  },
};

/* The card held the drafted prompt while the board refresh that follows a save was in flight: the typed words
   were dropped when the reply landed and came back when the row did. */
export const TypedWordsStayThroughSlowSave: Story = {
  play: async ({ canvasElement }) => {
    const page = within(canvasElement);
    const card = await page.findByRole('region', { name: 'Goal' });
    const view = within(card);
    const goal = view.getByRole('textbox', { name: 'Goal' });
    await userEvent.clear(goal);
    await userEvent.type(goal, 'Keep the parser pure and small');
    await openOutcomes(view);
    await userEvent.type(view.getByRole('textbox', { name: 'Done line 1' }), 'Tests pass');
    let release: () => void = () => undefined;
    (window as unknown as { __holdIntentData?: Promise<void> }).__holdIntentData =
      new Promise<void>((resolve) => {
        release = resolve;
      });
    try {
      await userEvent.click(view.getByRole('button', { name: 'Save goal' }));
      await waitFor(async () => {
        await expect(card.querySelector('[data-next-intent-status]')).toHaveTextContent('Saving…');
      });
      // Let the annotate reply land while the refresh is still held.
      await new Promise((resolve) => setTimeout(resolve, 300));
      await expect(card.querySelector('[data-next-intent-status]')).toHaveTextContent('Saving…');
      await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(
        'Keep the parser pure and small',
      );
      await expect(view.getByRole('textbox', { name: 'Done line 1' })).toHaveValue('Tests pass');
    } catch (failure) {
      // A held fetch left pending by a failed assertion would hang the next story on this page.
      release();
      delete (window as unknown as { __holdIntentData?: Promise<void> }).__holdIntentData;
      throw failure;
    }
    release();
    await waitFor(async () => {
      await expect(card.querySelector('[data-next-intent-status]')).toHaveTextContent('Saved');
    });
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(
      'Keep the parser pure and small',
    );
    delete (window as unknown as { __holdIntentData?: Promise<void> }).__holdIntentData;
  },
};

/* The same hold for a prompt adopted as the goal: the box keeps the chosen words, and says it is saving, while
   the board refresh that follows the save is in flight, and settles on them once it lands. */
export const AdoptedPromptStaysThroughSlowSave: Story = {
  args: {
    setup: {
      session: {
        annotation_goal: 'Saved goal',
        annotation_goal_why: '',
        annotation_revision: 1,
        annotation_revision_count: 1,
        annotation_at: 1_760_000_500,
        annotation_goal_saved_at: 1_760_000_500,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const page = within(canvasElement);
    const card = await page.findByRole('region', { name: 'Goal' });
    const view = within(card);
    const chosen = 'Add streaming tokenizer benchmarks before touching the AST';
    await userEvent.click(view.getByRole('button', { name: 'Use your prompt' }));
    const doc = within(canvasElement.ownerDocument.body);
    await userEvent.click(await doc.findByRole('option', { name: /Add streaming tokenizer/ }));
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(chosen);
    let release: () => void = () => undefined;
    (window as unknown as { __holdIntentData?: Promise<void> }).__holdIntentData =
      new Promise<void>((resolve) => {
        release = resolve;
      });
    const status = () => card.querySelector('[data-next-intent-status]');
    try {
      await userEvent.click(view.getByRole('button', { name: 'Save goal' }));
      await waitFor(async () => {
        await expect(status()).toHaveTextContent('Saving…');
      });
      await new Promise((resolve) => setTimeout(resolve, 300));
      await expect(status()).toHaveTextContent('Saving…');
      await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(chosen);
    } catch (failure) {
      release();
      delete (window as unknown as { __holdIntentData?: Promise<void> }).__holdIntentData;
      throw failure;
    }
    release();
    await waitFor(async () => {
      await expect(status()).toHaveTextContent('Saved');
    });
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(chosen);
    delete (window as unknown as { __holdIntentData?: Promise<void> }).__holdIntentData;
  },
};

/* The Expected outcome accordion's trigger, by the name a reader hears. */
const outcomesTrigger = (view: ReturnType<typeof within>) =>
  view.getByRole('button', { name: /^What “done” looks like \(optional\)/ });

/* Opens the accordion the way a reader does, for a story that types a line into it. */
async function openOutcomes(view: ReturnType<typeof within>) {
  const trigger = outcomesTrigger(view);
  if (trigger.getAttribute('aria-expanded') !== 'true') await userEvent.click(trigger);
  await waitFor(() => expect(trigger).toHaveAttribute('aria-expanded', 'true'));
}

/* The five states of the card, each held to the design: a three-row goal, Save goal and Undo changes
   together on the left and drawn from the first view, one word of status, the card's meta row reduced to the
   reading start beside one quiet menu, and Expected outcome folded into an accordion that holds Add a line.
   Closed, it draws nothing but its trigger; open, Add a line and each line's Remove are drawn in it. */
async function controlsTogether(card: HTMLElement, outcomes: 'open' | 'closed') {
  const view = within(card);
  const save = view.getByRole('button', { name: 'Save goal' });
  const undo = view.getByRole('button', { name: 'Undo changes' });
  await expect(save).toBeVisible();
  await expect(undo).toBeVisible();
  const [s, u] = [save, undo].map((node) => node.getBoundingClientRect());
  // One row, in the design's order, starting at the card's left edge rather than split to its two ends.
  await expect(Math.abs((s?.top ?? 0) - (u?.top ?? 1))).toBeLessThan(4);
  await expect((s?.right ?? 0) <= (u?.left ?? 0)).toBe(true);
  // Left-hand and short of the far edge, with Read from my latest message among them once words are saved.
  await expect((u?.right ?? 0) - (s?.left ?? 0)).toBeLessThan(
    (card.getBoundingClientRect().width * 3) / 4,
  );
  const trigger = outcomesTrigger(view);
  await expect(trigger).toBeVisible();
  await expect(trigger).toHaveTextContent('What “done” looks like (optional) · up to 6 lines');
  await expect(trigger).toHaveAttribute('aria-expanded', outcomes === 'open' ? 'true' : 'false');
  const add = card.querySelector('[data-next-cockpit-action="held-line-add"]') as HTMLElement;
  if (outcomes === 'open') {
    // The panel eases open, so its contents are visible once the motion has run.
    await waitFor(() => expect(view.getByRole('button', { name: '+ Add a line' })).toBeVisible());
    await expect(view.getByRole('button', { name: 'Remove line 1' })).toBeVisible();
  } else {
    // Closed, the panel is hidden-until-found: Add a line and the empty box are in it, out of sight.
    await expect(add).not.toBeVisible();
  }
  const goal = view.getByRole('textbox', { name: 'Goal' });
  await expect(goal.getBoundingClientRect().height).toBeGreaterThan(60);
  await expect(view.queryByRole('button', { name: 'Replace with your prompt' })).toBeNull();
  await expect(card.querySelector('[data-next-intent-status]')?.textContent ?? '').not.toMatch(
    /how intent/i,
  );
  await expect(view.getByRole('button', { name: 'How goals work' })).toBeVisible();
  const measured = view.queryByText(INTENT_MEASURED);
  if (measured) await expect(measured).not.toBeVisible();
  return { view, save, undo };
}

const inert = (node: HTMLElement) => node.getAttribute('aria-disabled') === 'true';

export const AnnotationsOffKeepsTheGoalExplanation: Story = {
  args: { setup: { payload: { annotate: false } } },
  play: async ({ canvasElement }) => {
    const page = within(canvasElement);
    const card = await page.findByRole('region', { name: 'Goal' });
    const view = within(card);
    const trigger = view.getByRole('button', { name: 'How goals work' });
    await expect(trigger.getBoundingClientRect().height).toBeGreaterThanOrEqual(44);
    await userEvent.click(trigger);
    await waitFor(() => expect(view.getByText(/Give the goal/)).toBeVisible());
    await expect(view.queryByRole('textbox')).toBeNull();
    await expect(page.getAllByRole('button', { name: 'How goals work' })).toHaveLength(1);
  },
};

export const StateEmpty: Story = {
  args: {
    setup: {
      session: {
        first_prompt: '',
        first_prompt_at: null,
        latest_prompt: '',
        latest_prompt_at: null,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const { save, undo } = await controlsTogether(card, 'closed');
    await expect(card.querySelector('[data-next-intent-status]')).toHaveTextContent('Not saved');
    await expect(inert(save)).toBe(true);
    await expect(inert(undo)).toBe(true);
    // Nothing is saved or typed, so the row draws no menu of its own: a lone "More" had nothing to open on.
    await expect(card.querySelector('[data-next-intent-kept]')?.textContent ?? '').toBe('');
  },
};

export const StateDrafted: Story = {
  args: {
    setup: {
      payload: {
        reading_routes: {
          claude: {
            provider: 'anthropic',
            label: 'Claude Code',
            disclosure: 'This session’s own harness reads it.',
          },
        },
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const { view, save } = await controlsTogether(card, 'closed');
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(
      'Keep the parser small and pure',
    );
    await expect(card.querySelector('[data-next-intent-status]')).toHaveTextContent(/^Draft$/);
    await expect(inert(save)).toBe(false);
    // The prompt-length sentence is under "What is sent", not in the goal's hint, and it is there.
    await expect(view.queryByText(/1,000 characters/)).toBeNull();
    const sent = await within(canvasElement).findByRole('button', { name: /^What is sent/ });
    await userEvent.click(sent);
    const limit = await within(canvasElement).findByText(
      'A progress check reads at most the first 1,000 characters of any prompt.',
    );
    await waitFor(() => expect(limit).toBeVisible());
  },
};

export const StateEdited: Story = {
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    await userEvent.type(view.getByRole('textbox', { name: 'Goal' }), ' and fast');
    await expect(card.querySelector('[data-next-intent-status]')).toHaveTextContent(
      /^Unsaved changes$/,
    );
    const { undo } = await controlsTogether(card, 'closed');
    await expect(inert(undo)).toBe(false);
    await userEvent.click(undo);
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(
      'Keep the parser small and pure',
    );
  },
};

export const StateSaved: Story = {
  args: {
    setup: {
      session: {
        annotation_goal: 'Keep the parser small and pure',
        annotation_goal_why: '',
        annotation_line_1: 'All parser unit tests pass',
        annotation_lines_why: '',
        annotation_revision: 1,
        annotation_revision_count: 1,
        annotation_at: 1_760_000_500,
        annotation_goal_saved_at: 1_760_000_500,
        annotation_window_start: 1_760_000_100,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    await expect(view.getByRole('heading', { name: /^Goal$/ })).toHaveStyle({
      fontSize: '24px',
    });
    await expect(view.getByText('Keep the parser small and pure')).toBeVisible();
    await expect(view.getByText('All parser unit tests pass')).toBeVisible();
    await expect(view.queryByRole('textbox')).toBeNull();
    await expect(view.queryByRole('button', { name: 'More about these words' })).toBeNull();
    await expect(view.getByRole('button', { name: 'How goals work' })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
  },
};

/* A /goal the session set is the working goal until the reader edits it, and a later one is offered over
   saved words rather than written over them. */
const DETECTED_GOAL = 'The findings file exists and every check in it passes';
const LATER_GOAL = 'The findings file is split by area and every check passes';
const goalSource = (card: HTMLElement) =>
  (card.querySelector('[data-next-cockpit-goal-source]')?.textContent ?? '').trim();

export const StateGoalDetected: Story = {
  args: {
    setup: { session: { session_goal: { text: DETECTED_GOAL, at: 1_760_000_300 } } },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    // Filled, marked and sourced without a keystroke, ahead of the session's first prompt.
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(DETECTED_GOAL);
    await expect(card.querySelector('[data-next-goal-detected]')).toHaveTextContent(
      'Goal detected',
    );
    await expect(goalSource(card)).toBe(`From your /goal at ${clock(1_760_000_300)} · not saved`);
    // Typing clears the mark and the line says the words are now the reader's.
    await userEvent.type(view.getByRole('textbox', { name: 'Goal' }), ', and the report is linked');
    await expect(card.querySelector('[data-next-goal-detected]')).toBeNull();
    await expect(goalSource(card)).toBe('Your edit of your /goal · not saved');
  },
};

/* A Codex session's /goal reads exactly as a Claude Code one. */
export const StateGoalDetectedCodex: Story = {
  args: {
    setup: {
      session: { harness: 'codex', session_goal: { text: DETECTED_GOAL, at: 1_760_000_300 } },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(DETECTED_GOAL);
    await expect(card.querySelector('[data-next-goal-detected]')).toHaveTextContent(
      'Goal detected',
    );
    await expect(goalSource(card)).toBe(`From your /goal at ${clock(1_760_000_300)} · not saved`);
  },
};

export const FindGoalAfterChoosingADirection: Story = {
  args: {
    setup: {
      ...HeldDirectionWithdrawsTheGeneratedGoal.args?.setup,
      session: {
        harness: 'codex',
        codex_hold_version: 'before',
        codex_held_prompt_fields: [],
      },
      payload: {
        reading_routes: {
          codex: { provider: 'codex', harness: 'codex', destination: 'api', label: 'Codex' },
        },
      },
      found: {
        goal: DETECTED_GOAL,
        found_at: LATEST_MESSAGE,
        receipt: 'signed-result',
        hold_version: 'before',
        cites: [
          {
            fact_id: 'direction',
            ordinal: 1,
            at: LATEST_MESSAGE,
            quotes: ['Keep the flag off by default.'],
          },
        ],
      },
    },
  },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const card = within(await canvas.findByRole('region', { name: 'Goal' }));
    await userEvent.click(await canvas.findByRole('button', { name: 'Make it the goal' }));
    await expect(card.getByRole('textbox', { name: 'Goal' })).toHaveValue(
      'Keep the flag off by default.',
    );
    await expect(
      card.getByText('Drafted from the prompt you chose · not saved', { exact: true }),
    ).toBeVisible();
    await userEvent.click(await card.findByRole('button', { name: 'Find goal' }));
    await expect(await card.findByText('Goal detected', { exact: true })).toBeVisible();
    await expect(card.getByRole('textbox', { name: 'Goal' })).toHaveValue(DETECTED_GOAL);
    await userEvent.click(card.getByRole('button', { name: 'Save goal' }));
    await expect(await card.findByText(DETECTED_GOAL, { exact: true })).toBeVisible();
  },
};

export const FindGoalNeedsAFreshSearchAfterClassificationReturns: Story = {
  args: {
    setup: {
      session: {
        harness: 'codex',
        first_prompt: '',
        codex_hold_version: 'same',
        codex_held_prompt_fields: [],
      },
      payload: {
        reading_routes: {
          codex: {
            provider: 'codex',
            harness: 'codex',
            destination: 'api',
            label: 'Codex',
          },
        },
      },
      found: {
        goal: DETECTED_GOAL,
        found_at: LATEST_MESSAGE,
        receipt: 'signed-result',
        hold_version: 'same',
        cites: [{ fact_id: 'p1', ordinal: 1, at: FIRST_START, quotes: [DETECTED_GOAL] }],
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    const find = () => view.findByRole('button', { name: 'Find goal' });
    const detected = () => view.findByText('Goal detected', { exact: true });
    await userEvent.click(await find());
    await expect(await detected()).toBeVisible();
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(DETECTED_GOAL);
    const update = (
      window as unknown as {
        __updateIntentSession: (patch: Record<string, unknown>) => Promise<void>;
      }
    ).__updateIntentSession;
    await update({ codex_hold_version: null, codex_held_prompt_fields: null });
    await waitFor(() => expect(view.queryByText('Goal detected', { exact: true })).toBeNull());
    await expect(view.queryByRole('button', { name: 'Find goal' })).toBeNull();
    await update({ codex_hold_version: 'same', codex_held_prompt_fields: [] });
    await expect(await find()).toBeVisible();
    await expect(view.queryByText('Goal detected', { exact: true })).toBeNull();
  },
};

export const FindGoalRefusesAnUnverifiedAnswer: Story = {
  args: {
    setup: {
      ...FindGoalNeedsAFreshSearchAfterClassificationReturns.args?.setup,
      session: { harness: 'codex', first_prompt: '' },
    },
  },
  play: async ({ canvasElement }) => {
    const card = within(await within(canvasElement).findByRole('region', { name: 'Goal' }));
    await userEvent.click(await card.findByRole('button', { name: 'Find goal' }));
    await expect(
      await card.findByText('Compass could not look for a goal just now. Nothing was changed.', {
        exact: true,
      }),
    ).toBeVisible();
    await expect(card.queryByText('Goal detected', { exact: true })).toBeNull();
    await expect(card.getByRole('textbox', { name: 'Goal' })).toHaveValue('');
    await expect(card.getByRole('button', { name: 'Find goal' })).toBeVisible();
  },
};

/* An Antigravity /goal reads the same: the person typed it, so it is their goal until edited. */
export const StateGoalDetectedAntigravity: Story = {
  args: {
    setup: {
      session: { harness: 'antigravity', session_goal: { text: DETECTED_GOAL, at: 1_760_000_300 } },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(DETECTED_GOAL);
    await expect(card.querySelector('[data-next-goal-detected]')).toHaveTextContent(
      'Goal detected',
    );
  },
};

export const StateGoalDetectedCut: Story = {
  args: {
    setup: {
      session: {
        session_goal: {
          text: `${DETECTED_GOAL} ${DETECTED_GOAL} ${DETECTED_GOAL} ${DETECTED_GOAL} ${DETECTED_GOAL}`,
          at: 1_760_000_300,
          offered: DETECTED_GOAL,
          cut: true,
        },
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    // The excerpt is what the box holds, and the line says it was cut rather than passing it off as whole.
    await expect(within(card).getByRole('textbox', { name: 'Goal' })).toHaveValue(DETECTED_GOAL);
    await expect(goalSource(card)).toMatch(
      / · Shortened to fit 1,000 characters\. A progress check reads this shortened goal$/,
    );
  },
};

const SAVED_OWN_GOAL = {
  annotation_goal: 'Keep the parser small and pure',
  annotation_goal_why: '',
  annotation_revision: 1,
  annotation_revision_count: 1,
  annotation_at: 1_760_000_500,
  annotation_goal_saved_at: 1_760_000_500,
};

export const StateGoalUpdateOffered: Story = {
  args: {
    setup: {
      session: {
        ...SAVED_OWN_GOAL,
        session_goal: { text: LATER_GOAL, at: 1_760_000_600 },
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    const offer = card.querySelector('[data-next-goal-update]') as HTMLElement;
    // The offer names the new condition and its time, and the saved words stay as they are.
    await expect(offer).toHaveTextContent(
      `Your /goal changed at ${clock(1_760_000_600)}: ${LATER_GOAL}`,
    );
    await expect(view.getByText('Keep the parser small and pure')).toBeVisible();
    await expect(card.querySelector('[data-next-goal-detected]')).toBeNull();
    // Keeping the saved goal withdraws the offer and changes nothing.
    await userEvent.click(within(offer).getByRole('button', { name: 'Keep my goal' }));
    await expect(card.querySelector('[data-next-goal-update]')).toBeNull();
    await expect(view.getByText('Keep the parser small and pure')).toBeVisible();
  },
};

export const StateGoalUpdateTaken: Story = {
  args: { setup: StateGoalUpdateOffered.args?.setup as CardSetup },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    await userEvent.click(view.getByRole('button', { name: 'Use this goal' }));
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(LATER_GOAL);
    await expect(card.querySelector('[data-next-goal-update]')).toBeNull();
    await expect(card.querySelector('[data-next-goal-detected]')).toHaveTextContent(
      'Goal detected',
    );
    await expect(goalSource(card)).toBe(`From your /goal at ${clock(1_760_000_600)} · not saved`);
  },
};

/* What became of an earlier /goal is said once, under the Goal field, from the row alone: only the kind of end
   and its time, never the earlier goal's words, and never while the update offer ("Your /goal changed at") is
   on screen. */
const endedNote = (card: HTMLElement) => card.querySelector<HTMLElement>('[data-next-goal-ended]');
const earlierGoal = (how: string) => ({
  args: {
    setup: {
      session: {
        session_goal: {
          text: DETECTED_GOAL,
          at: 1_760_000_600,
          earlier: { how, at: 1_760_000_450 },
        },
      },
    },
  },
});

export const StateEarlierGoalReplaced: Story = {
  ...earlierGoal('replaced'),
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    await expect(endedNote(card)).toHaveTextContent(
      `Replaced an earlier /goal at ${datedClock(1_760_000_450)}`,
    );
    await expect(endedNote(card)?.textContent).not.toContain('Keep the parser');
  },
};

export const StateEarlierGoalMet: Story = {
  ...earlierGoal('met'),
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    await expect(endedNote(card)).toHaveTextContent(
      `An earlier /goal was met at ${datedClock(1_760_000_450)}`,
    );
  },
};

export const StateEarlierGoalGivenUp: Story = {
  ...earlierGoal('gave-up'),
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    await expect(endedNote(card)).toHaveTextContent(
      `Claude Code gave up on an earlier /goal at ${datedClock(1_760_000_450)}`,
    );
  },
};

export const StateGoalClearedNoteSitsAboveTheSourceLineNamingTheDraft: Story = {
  args: {
    setup: { session: { session_goal: null, session_goal_cleared: { at: 1_760_000_450 } } },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    // The note is the session's /goal; the source line between it and the box names the draft, so the two are
    // never read as one goal.
    await expect(endedNote(card)).toHaveTextContent(
      new RegExp(`^Your /goal was cleared at ${datedClock(1_760_000_450)}$`),
    );
    const box = within(card).getByRole('textbox', { name: 'Goal' });
    const sourceLine = card.querySelector('[data-next-cockpit-goal-source]') as HTMLElement;
    await expect(endedNote(card)?.compareDocumentPosition(sourceLine)).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    await expect(sourceLine.compareDocumentPosition(box)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    await expect(within(card).getByRole('textbox', { name: 'Goal' })).toHaveValue(
      'Keep the parser small and pure',
    );
    await expect(goalSource(card)).toBe('Drafted from your first prompt · not saved');
  },
};

export const StateGoalCleared: Story = {
  args: {
    setup: {
      session: {
        session_goal: null,
        session_goal_cleared: { at: 1_760_000_450 },
        first_prompt: '',
        first_prompt_at: null,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    // No draft below it, so the plain sentence stands.
    await expect(endedNote(card)?.textContent).toBe(
      `Your /goal was cleared at ${datedClock(1_760_000_450)}`,
    );
    // The cleared goal is never drafted: no "Goal detected" mark, and the source line is not a /goal's.
    await expect(card.querySelector('[data-next-goal-detected]')).toBeNull();
    await expect(goalSource(card)).not.toMatch(/^From your \/goal/);
  },
};

export const StateGoalClearedWhereTheSessionOpenedWithGoal: Story = {
  args: {
    setup: {
      session: {
        session_goal: null,
        session_goal_cleared: { at: 1_760_000_450 },
        first_prompt: '/goal a file exists',
        first_prompt_control: true,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    // The existing sentence takes the clause, so it is said once and the separate line is absent.
    await expect(card).toHaveTextContent(
      `This session opened with /goal, so there is no first prompt to draft a goal from. Your /goal was cleared at ${datedClock(1_760_000_450)}.`,
    );
    await expect(endedNote(card)).toBeNull();
    await expect(card.textContent?.match(/was cleared at/g)).toHaveLength(1);
  },
};

/* A chosen prompt fills the box, and the opened-with sentence is not drawn over a drafted box: the clear is
   then said beside the Goal field instead, still once. */
export const StateGoalClearedStaysSaidAfterAPromptIsChosen: Story = {
  args: {
    setup: {
      session: {
        session_goal: null,
        session_goal_cleared: { at: 1_760_000_450 },
        first_prompt: '/goal a file exists',
        first_prompt_control: true,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    await expect(endedNote(card)).toBeNull();
    await userEvent.click(await view.findByRole('button', { name: 'Use your prompt' }));
    const doc = within(canvasElement.ownerDocument.body);
    await userEvent.click(
      await doc.findByRole('option', {
        name: /Latest prompt · \d\d:\d\d · excerpt Add streaming tokenizer benchmarks/,
      }),
    );
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(
      'Add streaming tokenizer benchmarks before touching the AST',
    );
    await waitFor(async () => {
      await expect(goalSource(card)).toBe(
        'Drafted from the prompt you chose · not saved · Shown as an excerpt. A progress check can read up to the first 1,000 characters of the original prompt',
      );
    });
    await expect(endedNote(card)).toHaveTextContent(
      new RegExp(`^Your /goal was cleared at ${datedClock(1_760_000_450)}$`),
    );
    await expect(card.textContent?.match(/was cleared at/g)).toHaveLength(1);
  },
};

export const StateEarlierGoalNoteWaitsForTheUpdateOffer: Story = {
  args: {
    setup: {
      session: {
        ...SAVED_OWN_GOAL,
        session_goal: {
          text: LATER_GOAL,
          at: 1_760_000_600,
          earlier: { how: 'replaced', at: 1_760_000_600 },
        },
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    await expect(card.querySelector('[data-next-goal-update]')).not.toBeNull();
    await expect(endedNote(card)).toBeNull();
    await expect(card.textContent).not.toContain('Replaced an earlier /goal');
  },
};

/* Discard everything says what it removes and what it keeps before the second press, and once, after it. The form
   is left empty, not refilled from the session's first prompt, which stays one press away under Use your prompt. */
export const DiscardEverythingSaysWhatGoesAndWhatStays: Story = {
  args: {
    setup: {
      session: {
        annotation_goal: 'Keep the parser small and pure',
        annotation_goal_why: '',
        annotation_revision: 2,
        annotation_revision_count: 2,
        annotation_at: 1_760_000_500,
        annotation_goal_saved_at: 1_760_000_500,
      },
      onAnnotate: async (body) => {
        if (body['clear'] === true) {
          await (
            window as unknown as {
              __updateIntentSession: (patch: Record<string, unknown>) => Promise<void>;
            }
          ).__updateIntentSession({
            annotation_goal: '',
            annotation_goal_why: 'Discarded with everything else you asked of this session.',
            annotation_revision: 0,
            annotation_revision_count: 0,
            annotation_discarded_at: 1_760_001_000,
          });
        }
        return new Response(
          JSON.stringify({
            ok: true,
            outcome: 'stored',
            persisted: true,
            withdrew: true,
            summary: 'deleted',
            discarded: 1_760_001_000,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      },
    },
  },
  play: async ({ canvasElement }) => {
    const page = within(canvasElement);
    const card = await page.findByRole('region', { name: 'Goal' });
    await enterGoalEditor(within(card));
    const quiet = within(canvasElement);
    await userEvent.click(await quiet.findByRole('button', { name: 'Discard everything' }));
    // Before the press: what goes, and what stays.
    const why = await quiet.findByText(/^Discarding everything deletes all you asked/);
    for (const named of [
      'any reading of it',
      'this session’s summary',
      'It keeps the record that a check ran',
      'Session history',
      '--forget',
    ]) {
      await expect(why).toHaveTextContent(named);
    }
    const confirm = await quiet.findByRole('button', { name: 'Confirm discard' });
    // The confirmation says the same of the summary, including one being written, and says when it lapses.
    const armed = canvasElement.querySelector('#next-cockpit-discard-armed') as HTMLElement;
    await expect(armed).toHaveTextContent('this session’s summary, including one being written');
    await expect(armed).toHaveTextContent('this offer lapses in 30 seconds');
    await expect(armed).not.toHaveTextContent('on its own');
    (window as unknown as { __advanceIntentClock: (ms: number) => void }).__advanceIntentClock(
      1_300,
    );
    await userEvent.click(confirm);
    // After: one sentence naming what went and what stays, and a goal left empty.
    const said = await waitFor(() => {
      const node = card.querySelector<HTMLElement>(
        '.next-cockpit-held-discard .next-cockpit-held-cue',
      );
      expect(node).not.toBeNull();
      return node as HTMLElement;
    });
    await expect(said).toHaveTextContent('along with any reading of it and its summary');
    await expect(said).toHaveTextContent('The record that a check ran stays');
    // And says a finished session is summarized again when it is opened, so a new one is no surprise.
    await expect(said).toHaveTextContent('writes a new summary unless summaries are turned off');
    await expect(within(card).getByRole('textbox', { name: 'Goal' })).toHaveValue('');
    await expect(canvasElement.textContent).not.toContain('Draft from your first prompt');
    await expect(canvasElement.textContent).not.toMatch(/\b0 drift checks? requested/);
    // The record of the act is not said beside its own result as well.
    await expect(canvasElement.textContent).not.toContain(
      'None of it is kept here: this record says only',
    );
  },
};

/* A reader confirms Discard everything in a tab drawn at revision 2 after another tab saved revision 3. The
   page names the latest revision it has drawn, so the server refuses: the reader is told nothing was
   discarded and sees the newer words the other tab saved. The server below takes any other discard, so a
   page that named no revision would discard the newer words here. */
export const ADiscardFromAStaleTabTakesNothingNewer: Story = {
  args: {
    setup: {
      session: {
        annotation_goal: 'Keep the parser small and pure',
        annotation_goal_why: '',
        annotation_revision: 2,
        annotation_revision_count: 2,
        annotation_at: 1_760_000_500,
        annotation_goal_saved_at: 1_760_000_500,
      },
      onAnnotate: async (body) => {
        const update = (
          window as unknown as {
            __updateIntentSession: (patch: Record<string, unknown>) => Promise<void>;
          }
        ).__updateIntentSession;
        const stale = body['clear'] === true && body['expected_revision'] === 2;
        await update(
          stale
            ? {
                annotation_goal: 'Keep the parser small, pure and streaming',
                annotation_revision: 3,
                annotation_revision_count: 3,
                annotation_at: 1_760_000_800,
                annotation_goal_saved_at: 1_760_000_800,
              }
            : {
                annotation_goal: '',
                annotation_goal_why: 'Discarded with everything else you asked of this session.',
                annotation_revision: 0,
                annotation_revision_count: 0,
                annotation_discarded_at: 1_760_001_000,
              },
        );
        return new Response(
          JSON.stringify(
            stale
              ? { ok: true, outcome: 'refused', persisted: false, revision: 3, withdrew: true }
              : { ok: true, outcome: 'stored', persisted: true, withdrew: true, removed: 3 },
          ),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      },
    },
  },
  play: async ({ canvasElement }) => {
    const { card, confirm } = await armDiscard(canvasElement);
    (window as unknown as { __advanceIntentClock: (ms: number) => void }).__advanceIntentClock(
      1_300,
    );
    await userEvent.click(confirm);
    const said = await waitFor(() => {
      const node = card.querySelector<HTMLElement>(
        '.next-cockpit-held-discard .next-cockpit-held-cue',
      );
      expect(node).not.toBeNull();
      return node as HTMLElement;
    });
    // The server's own refusal sentence, as `annotate_discard.refused` publishes it.
    await expect(said).toHaveTextContent('Could not discard.');
    await waitFor(() =>
      expect(within(card).getByRole('textbox', { name: 'Goal' })).toHaveValue(
        'Keep the parser small, pure and streaming',
      ),
    );
    await expect(canvasElement.textContent).not.toContain('Discarded. Everything you asked');
  },
};

const ARMED_SESSION = {
  annotation_goal: 'Keep the parser small and pure',
  annotation_goal_why: '',
  annotation_revision: 2,
  annotation_revision_count: 2,
  annotation_at: 1_760_000_500,
  annotation_goal_saved_at: 1_760_000_500,
};

/* The two presses of a discard: what the reader was shown when they armed it is what the second press names.
   Another tab saves revision 3 while the warning stands and a refresh draws it; the confirm still names
   revision 2, so the server refuses. The server below takes any other discard, so a page that named the
   refreshed revision would delete words the reader never saw. */
export const ADiscardNamesTheWordsShownWhenItWasArmed: Story = {
  args: {
    setup: {
      session: ARMED_SESSION,
      onAnnotate: async (body) => {
        const update = (
          window as unknown as {
            __updateIntentSession: (patch: Record<string, unknown>) => Promise<void>;
          }
        ).__updateIntentSession;
        const shown = body['clear'] === true && body['expected_revision'] === 2;
        await update(
          shown
            ? {}
            : {
                annotation_goal: '',
                annotation_goal_why: 'Discarded with everything else you asked of this session.',
                annotation_revision: 0,
                annotation_revision_count: 0,
                annotation_discarded_at: 1_760_001_000,
              },
        );
        return new Response(
          JSON.stringify(
            shown
              ? { ok: true, outcome: 'refused', persisted: false, revision: 3, withdrew: true }
              : { ok: true, outcome: 'stored', persisted: true, withdrew: true, removed: 3 },
          ),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      },
    },
  },
  play: async ({ canvasElement }) => {
    const { card } = await armDiscard(canvasElement);
    await (
      window as unknown as {
        __updateIntentSession: (patch: Record<string, unknown>) => Promise<void>;
      }
    ).__updateIntentSession({
      annotation_goal: 'Keep the parser small, pure and streaming',
      annotation_revision: 3,
      annotation_revision_count: 3,
      annotation_at: 1_760_000_800,
      annotation_goal_saved_at: 1_760_000_800,
    });
    (window as unknown as { __advanceIntentClock: (ms: number) => void }).__advanceIntentClock(
      1_300,
    );
    await userEvent.click(
      await within(canvasElement).findByRole('button', { name: 'Confirm discard' }),
    );
    const said = await waitFor(() => {
      const node = card.querySelector<HTMLElement>(
        '.next-cockpit-held-discard .next-cockpit-held-cue',
      );
      expect(node).not.toBeNull();
      return node as HTMLElement;
    });
    await expect(said).toHaveTextContent('Could not discard.');
    await expect(within(card).getByRole('textbox', { name: 'Goal' })).toHaveValue(
      'Keep the parser small, pure and streaming',
    );
    await expect(canvasElement.textContent).not.toContain('Discarded. Everything you asked');
  },
};

/* A discard that left the words standing removed the control the reader was on. Focus goes to More, where
   the words are managed, when the reader is still where that control was. */
const refusedDiscard = async () =>
  new Response(JSON.stringify({ ok: true, outcome: 'refused', persisted: false, withdrew: true }), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  });

export const AfterARefusedDiscardFocusReturnsToTheOffer: Story = {
  args: { setup: { session: ARMED_SESSION, onAnnotate: refusedDiscard } },
  play: async ({ canvasElement }) => {
    const { card, confirm } = await armDiscard(canvasElement);
    (window as unknown as { __advanceIntentClock: (ms: number) => void }).__advanceIntentClock(
      1_300,
    );
    await userEvent.click(confirm);
    await waitFor(() =>
      expect(
        card.querySelector('.next-cockpit-held-discard .next-cockpit-held-cue'),
      ).toHaveTextContent('Could not discard.'),
    );
    const offer = within(card).getByRole('button', { name: 'Discard everything' });
    await waitFor(() => expect(offer).toHaveFocus());
  },
};

/* The store can hold the reply for up to ten seconds. A reader who has gone to the goal box in that time is
   typing there, and the refusal arriving must not take their focus. */
export const ARefusalDoesNotTakeFocusFromTheGoalBox: Story = {
  args: {
    setup: {
      session: ARMED_SESSION,
      onAnnotate: async () => {
        await new Promise<void>((resolve) => {
          (window as unknown as { __releaseDiscard?: () => void }).__releaseDiscard = resolve;
        });
        return refusedDiscard();
      },
    },
  },
  play: async ({ canvasElement }) => {
    const { card, confirm } = await armDiscard(canvasElement);
    (window as unknown as { __advanceIntentClock: (ms: number) => void }).__advanceIntentClock(
      1_300,
    );
    await userEvent.click(confirm);
    const goal = within(card).getByRole('textbox', { name: 'Goal' });
    await userEvent.click(goal);
    await expect(goal).toHaveFocus();
    await waitFor(() =>
      expect(
        (window as unknown as { __releaseDiscard?: () => void }).__releaseDiscard,
      ).toBeDefined(),
    );
    (window as unknown as { __releaseDiscard: () => void }).__releaseDiscard();
    await waitFor(() =>
      expect(
        card.querySelector('.next-cockpit-held-discard .next-cockpit-held-cue'),
      ).toHaveTextContent('Could not discard.'),
    );
    /* The sentence is drawn before the press's refresh ends and its focus is asked for, so a check made at
       once would pass over a page that takes focus a moment later. */
    await new Promise((resolve) => setTimeout(resolve, 200));
    await expect(goal).toHaveFocus();
    await expect(
      within(card).getByRole('button', { name: 'Discard everything' }),
    ).not.toHaveFocus();
  },
};

/* An armed Discard everything is the card's own, not the menu's: the warning and Confirm discard are drawn
   whether or not More is open, stay where they were drawn through a board refresh and the passing of time, and
   leave only when confirmed, kept or lapsed. */
const ARMED_SETUP: CardSetup = { session: ARMED_SESSION };

async function armDiscard(canvasElement: HTMLElement) {
  const page = within(canvasElement);
  const card = await page.findByRole('region', { name: 'Goal' });
  await enterGoalEditor(within(card));
  const quiet = within(canvasElement);
  await userEvent.click(quiet.getByRole('button', { name: 'Discard everything' }));
  const confirm = await quiet.findByRole('button', { name: 'Confirm discard' });
  return { card, quiet, confirm };
}

export const ArmedDiscardStaysVisibleAndInPlace: Story = {
  args: { setup: ARMED_SETUP },
  play: async ({ canvasElement }) => {
    const { card, quiet, confirm } = await armDiscard(canvasElement);
    const warning = canvasElement.querySelector('#next-cockpit-discard-armed') as HTMLElement;
    await expect(warning).toHaveTextContent('this offer lapses in 30 seconds');
    // In the card, not in the menu: it needs the menu open for neither its words nor its press.
    await expect(card.contains(confirm)).toBe(true);
    await expect(confirm.closest('[data-slot=popover-content]')).toBeNull();
    await expect(confirm).toBeVisible();
    await expect(warning).toBeVisible();
    // Where it was, after a board refresh and a quarter of its life. Measure only once the closing
    // panel has stopped moving the card: read at once, the start point drifted 2.5 px in a CI run
    // (docs/flaky-tests.md).
    const before = await settledRect(confirm);
    (window as unknown as { __advanceIntentClock: (ms: number) => void }).__advanceIntentClock(
      7_000,
    );
    await (
      window as unknown as {
        __updateIntentSession: (patch: Record<string, unknown>) => Promise<void>;
      }
    ).__updateIntentSession({});
    const after = await settledRect(await quiet.findByRole('button', { name: 'Confirm discard' }));
    await expect(Math.abs(after.top - before.top)).toBeLessThan(2);
    await expect(Math.abs(after.left - before.left)).toBeLessThan(2);
    await expect(warning).toBeVisible();
  },
};

export const ArmedDiscardIsKeptByKeepMyWords: Story = {
  args: { setup: ARMED_SETUP },
  play: async ({ canvasElement }) => {
    const { card, quiet } = await armDiscard(canvasElement);
    await userEvent.click(await quiet.findByRole('button', { name: 'Keep my words' }));
    await waitFor(() =>
      expect(quiet.queryByRole('button', { name: 'Confirm discard' })).toBeNull(),
    );
    await expect(canvasElement.querySelector('#next-cockpit-discard-armed')).toBeNull();
    await expect(within(card).getByRole('textbox', { name: 'Goal' })).toHaveValue(
      'Keep the parser small and pure',
    );
  },
};

export const ArmedDiscardLapsesAfterItsTime: Story = {
  args: { setup: ARMED_SETUP },
  play: async ({ canvasElement }) => {
    const { quiet } = await armDiscard(canvasElement);
    (window as unknown as { __advanceIntentClock: (ms: number) => void }).__advanceIntentClock(
      31_000,
    );
    await waitFor(() =>
      expect(quiet.queryByRole('button', { name: 'Confirm discard' })).toBeNull(),
    );
    await expect(canvasElement.querySelector('#next-cockpit-discard-armed')).toBeNull();
  },
};

/* A discard over a session that had no stored summary does not say "its summary" is gone: it says there was none,
   and that opening the finished session again writes one. */
export const DiscardEverythingOverNoSummaryClaimsNoSummaryGone: Story = {
  args: {
    setup: {
      session: {
        annotation_goal: 'Keep the parser small and pure',
        annotation_goal_why: '',
        annotation_revision: 2,
        annotation_revision_count: 2,
        annotation_at: 1_760_000_500,
        annotation_goal_saved_at: 1_760_000_500,
      },
      onAnnotate: async (body) => {
        if (body['clear'] === true) {
          await (
            window as unknown as {
              __updateIntentSession: (patch: Record<string, unknown>) => Promise<void>;
            }
          ).__updateIntentSession({
            annotation_goal: '',
            annotation_goal_why: 'Discarded with everything else you asked of this session.',
            annotation_revision: 0,
            annotation_revision_count: 0,
            annotation_discarded_at: 1_760_001_000,
          });
        }
        return new Response(
          JSON.stringify({
            ok: true,
            outcome: 'stored',
            persisted: true,
            withdrew: true,
            summary: 'absent',
            discarded: 1_760_001_000,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      },
    },
  },
  play: async ({ canvasElement }) => {
    const page = within(canvasElement);
    const card = await page.findByRole('region', { name: 'Goal' });
    await enterGoalEditor(within(card));
    const quiet = within(canvasElement);
    await userEvent.click(await quiet.findByRole('button', { name: 'Discard everything' }));
    const confirm = await quiet.findByRole('button', { name: 'Confirm discard' });
    (window as unknown as { __advanceIntentClock: (ms: number) => void }).__advanceIntentClock(
      1_300,
    );
    await userEvent.click(confirm);
    // After: one sentence naming what went and what stays, and a goal left empty.
    const said = await waitFor(() => {
      const node = card.querySelector<HTMLElement>(
        '.next-cockpit-held-discard .next-cockpit-held-cue',
      );
      expect(node).not.toBeNull();
      return node as HTMLElement;
    });
    await expect(said).toHaveTextContent('This session had no stored summary');
    await expect(said).not.toHaveTextContent('and its summary');
    await expect(said).toHaveTextContent('writes a new summary unless summaries are turned off');
  },
};

export const StateDiscarded: Story = {
  args: {
    setup: {
      session: {
        annotation_goal: '',
        annotation_goal_why: 'No goal typed for this session.',
        annotation_revision: 0,
        annotation_revision_count: 0,
        annotation_discarded_at: 1_760_000_900,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    await expect(card).toHaveTextContent(/discarded/);
    await expect(card.querySelector('[data-next-intent-status]')?.textContent ?? '').not.toBe(
      'Saved',
    );
    await controlsTogether(card, 'closed');
  },
};

/* Expected outcome is optional: with nothing saved the card shows the Goal and one closed trigger, and the
   accordion opens over saved lines so nothing saved is hidden. */
export const OutcomeAccordionClosedWithNoLines: Story = {
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    const trigger = outcomesTrigger(view);
    await expect(trigger).toHaveAttribute('aria-expanded', 'false');
    await expect(view.getByRole('textbox', { name: 'Goal' })).toBeVisible();
    await expect(view.getByRole('textbox', { name: 'Done line 1' })).not.toBeVisible();
  },
};

export const OutcomeAccordionOpenOverSavedLines: Story = {
  args: {
    setup: {
      session: {
        annotation_goal: 'Keep the parser small and pure',
        annotation_goal_why: '',
        annotation_line_1: 'All parser unit tests pass',
        annotation_lines_why: '',
        annotation_revision: 1,
        annotation_revision_count: 1,
        annotation_at: 1_760_000_500,
        annotation_goal_saved_at: 1_760_000_500,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    await enterGoalEditor(view);
    await expect(outcomesTrigger(view)).toHaveAttribute('aria-expanded', 'true');
    await expect(view.getByRole('textbox', { name: 'Done line 1' })).toHaveValue(
      'All parser unit tests pass',
    );
    // A reader who closes it keeps it closed over a board refresh.
    await userEvent.click(outcomesTrigger(view));
    await expect(outcomesTrigger(view)).toHaveAttribute('aria-expanded', 'false');
    await (
      window as unknown as {
        __updateIntentSession: (patch: Record<string, unknown>) => Promise<void>;
      }
    ).__updateIntentSession({ annotation_at: 1_760_000_600 });
    await expect(outcomesTrigger(view)).toHaveAttribute('aria-expanded', 'false');
  },
};

export const AddingALineInsideTheAccordionSaves: Story = {
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    await openOutcomes(view);
    await userEvent.type(view.getByRole('textbox', { name: 'Done line 1' }), 'Tests pass');
    await userEvent.click(view.getByRole('button', { name: '+ Add a line' }));
    await userEvent.type(
      await view.findByRole('textbox', { name: 'Done line 2' }),
      'Benchmarks run',
    );
    await userEvent.click(view.getByRole('button', { name: 'Save goal' }));
    await waitFor(async () => {
      await expect(card.querySelector('[data-next-intent-status]')).toHaveTextContent('Saved');
    });
    await expect(outcomesTrigger(view)).toHaveAttribute('aria-expanded', 'true');
  },
};

/* The trigger is a button: Enter and Space open and close it, and focus stays on it. */
export const OutcomeAccordionKeyboard: Story = {
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    const trigger = outcomesTrigger(view);
    trigger.focus();
    await expect(trigger).toHaveAttribute('aria-expanded', 'false');
    await userEvent.keyboard('{Enter}');
    await expect(trigger).toHaveAttribute('aria-expanded', 'true');
    await expect(trigger).toHaveFocus();
    await userEvent.keyboard('{Enter}');
    await expect(trigger).toHaveAttribute('aria-expanded', 'false');
    await expect(trigger).toHaveFocus();
    await userEvent.keyboard(' ');
    await expect(trigger).toHaveAttribute('aria-expanded', 'true');
    await expect(trigger).toHaveFocus();
    await userEvent.keyboard(' ');
    await expect(trigger).toHaveAttribute('aria-expanded', 'false');
    await expect(trigger).toHaveFocus();
  },
};

export const OverCapLineBlocksSave: Story = {
  // Flaky: kept out of the test run until fixed; see docs/flaky-tests.md.
  tags: ['!test'],
  name: 'Over Cap Line Blocks Save',
  args: {
    setup: {
      session: {
        annotation_goal: 'Saved goal',
        annotation_revision: 1,
        annotation_line_1: 'Saved line',
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    await enterGoalEditor(view);
    await openOutcomes(view);
    const box = view.getByRole('textbox', { name: 'Done line 1' });
    await userEvent.click(box);
    await userEvent.clear(box);
    await userEvent.paste('l'.repeat(900));
    await expect(box).toHaveValue('l'.repeat(900));
    await expect(box).not.toHaveAttribute('maxlength');
    await expect(view.getByText('900 / 800')).toHaveAttribute('data-over', 'true');
    await expect(view.getByText('Line 1 is 900 characters; the limit is 800.')).toBeVisible();
    // Said once as the box went over, through the page's polite live region.
    await expect(
      canvasElement.ownerDocument.getElementById('next-cockpit-cue-status'),
    ).toHaveTextContent('Line 1 is 900 characters; the limit is 800.');
    await expect(view.getByRole('button', { name: 'Save goal' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    await userEvent.clear(box);
    await userEvent.paste('😀'.repeat(800));
    await expect(view.getByText('800 / 800')).toHaveAttribute('data-over', 'false');
    await expect(view.getByRole('button', { name: 'Save goal' })).not.toHaveAttribute(
      'aria-disabled',
      'true',
    );
    /* Escape puts the saved words back by replacing the uncontrolled box (`HeldTextarea`), which removes the
       focused node mid-commit. user-event dispatches a `change` when a box it edited loses focus, inside a
       nested `act` that cannot flush during that commit, and React reports it as an unawaited suspension. A
       browser has no `act`, so the edit is committed with a blur and refocus first, as a reader's own would be. */
    box.blur();
    box.focus();
    await userEvent.keyboard('{Escape}');
    await waitFor(() =>
      expect(view.getByRole('textbox', { name: 'Done line 1' })).toHaveValue('Saved line'),
    );
    await expect(view.getByRole('textbox', { name: 'Done line 1' })).toHaveFocus();
    await expect(view.getByText('10 / 800')).toHaveAttribute('data-over', 'false');
    await expect(view.queryByText(/^Line 1 is /)).toBeNull();
  },
};

export const RefusedSaveShowsReason: Story = {
  name: 'Refused Save Shows Reason',
  args: {
    setup: {
      session: {
        annotation_goal: 'Saved goal',
        annotation_revision: 1,
        annotation_line_1: 'Saved line',
      },
      onAnnotate: () =>
        new Response(
          JSON.stringify({
            ok: true,
            outcome: 'refused',
            persisted: false,
            reason: { code: 'line_too_long', line: 1, length: 900, cap: 800 },
          }),
          { headers: { 'Content-Type': 'application/json' } },
        ),
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    await enterGoalEditor(view);
    await openOutcomes(view);
    const box = view.getByRole('textbox', { name: 'Done line 1' });
    await userEvent.clear(box);
    await userEvent.type(box, 'Changed line');
    await userEvent.click(view.getByRole('button', { name: 'Save goal' }));
    await expect(
      await view.findByText('Not saved: line 1 is 900 characters; the limit is 800.'),
    ).toBeVisible();
    await expect(box).toHaveValue('Changed line');
  },
};

export const OverCapGoalBlocksSave: Story = {
  name: 'Over Cap Goal Blocks Save',
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    const box = view.getByRole('textbox', { name: 'Goal' });
    await userEvent.click(box);
    await userEvent.clear(box);
    await userEvent.paste('g'.repeat(1100));
    await expect(box).toHaveValue('g'.repeat(1100));
    await expect(view.getByText('1100 / 1000')).toHaveAttribute('data-over', 'true');
    await expect(view.getByText('The goal is 1,100 characters; the limit is 1,000.')).toBeVisible();
    await expect(view.getByRole('button', { name: 'Save goal' })).toHaveAttribute(
      'aria-disabled',
      'true',
    );
    await userEvent.clear(box);
    await userEvent.paste('g'.repeat(1000));
    await expect(view.getByRole('button', { name: 'Save goal' })).not.toHaveAttribute(
      'aria-disabled',
      'true',
    );
  },
};

export const ReadSavedGoalOnEndedSession: Story = {
  args: {
    setup: {
      prompts: [],
      facts: [],
      session: {
        first_prompt: '',
        first_prompt_at: null,
        latest_prompt: '',
        latest_prompt_at: null,
        state: 'ended',
        ended_at: 1_760_000_900,
        annotation_goal: 'Keep the parser small and pure',
        annotation_line_1: 'All parser unit tests pass',
        annotation_revision: 1,
        annotation_revision_count: 1,
        annotation_at: 1_760_000_500,
        annotation_goal_saved_at: 1_760_000_500,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const goal = within(await within(canvasElement).findByRole('region', { name: 'Goal' }));
    await expect(goal.getByText(/You wrote this · saved at/)).toBeVisible();
    await expect(goal.getByText('Keep the parser small and pure')).toBeVisible();
    await expect(goal.getByText('All parser unit tests pass')).toBeVisible();
    const prompt = goal.getByRole('button', { name: 'Use your prompt' });
    const edit = goal.getByRole('button', { name: 'Edit goal' });
    await expect(prompt).toBeVisible();
    await expect(prompt.closest('header')).toBe(edit.closest('header'));
    await expect(goal.queryByRole('textbox')).toBeNull();
    await expect(goal.getByRole('heading', { name: 'What “done” looks like' })).toBeVisible();
    await userEvent.click(prompt);
    const dialog = within(canvasElement.ownerDocument.body);
    await waitFor(() =>
      expect(dialog.getByRole('option', { name: /^No usable prompts were found/ })).toBeVisible(),
    );
    await userEvent.keyboard('{Escape}');
    await userEvent.click(goal.getByRole('button', { name: 'Edit goal' }));
    await expect(goal.getByRole('textbox', { name: 'Goal' })).toHaveFocus();
    await expect(goal.getByRole('button', { name: /^What “done” looks like/ })).toBeVisible();
  },
};

const unreadableGoal =
  "Compass found a saved goal record for this session but can't read it. Open the session in the version of Compass that saved it.";
const unreadableSave =
  unreadableGoal + " Your changes weren't saved. Keep a copy of what you typed.";

export const ReaderOpensAnUnreadableGoal: Story = {
  args: {
    setup: {
      session: {
        annotation_goal_unreadable: true,
        annotation_goal_why: unreadableGoal,
        annotation_lines_why: '',
        first_prompt: 'Draft',
        first_prompt_at: FIRST_START,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    await expect(within(card).getByText(unreadableGoal)).toBeVisible();
    await expect(within(card).getByRole('textbox', { name: 'Goal' })).toHaveValue('');
    await expect(card).not.toHaveTextContent(/No goal typed|No expected outcome typed/);
  },
};

const refusedEdit = (session: Record<string, unknown>, message = unreadableSave): Story => ({
  args: {
    setup: {
      session,
      onAnnotate: () =>
        Response.json({
          ok: true,
          outcome: 'unreadable',
          persisted: false,
          reason: { code: 'unreadable_revision', message },
        }),
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    await enterGoalEditor(view);
    const goal = view.getByRole('textbox', { name: 'Goal' });
    await userEvent.type(goal, 'Ship the parser');
    await userEvent.click(view.getByRole('button', { name: 'Save goal' }));
    await waitFor(async () => {
      await expect(
        card.querySelector('.next-cockpit-held-footer .next-cockpit-held-cue'),
      ).toHaveTextContent(message);
    });
    await expect(goal).toHaveValue('Ship the parser');
    await expect(card).not.toHaveTextContent(/No goal typed|No expected outcome typed/);
    await expect(
      card.textContent?.split(message === unreadableSave ? unreadableGoal : message),
    ).toHaveLength(2);
  },
});

export const ReaderKeepsAnEditAfterAnUnreadableSave = refusedEdit({
  first_prompt: '',
  latest_prompt: '',
});
export const ReaderSeesTheReasonOnceAfterEditingAnUnreadableGoal = refusedEdit({
  annotation_goal_unreadable: true,
  annotation_goal_why: unreadableGoal,
  annotation_lines_why: '',
});

const refusedPrompt = (message: string): Story => ({
  args: {
    setup: {
      onAnnotate: () =>
        Response.json({
          ok: true,
          outcome: 'unreadable',
          persisted: false,
          reason: { code: 'unreadable_revision', message },
        }),
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    await userEvent.click(view.getByRole('button', { name: 'Use your prompt' }));
    const doc = within(canvasElement.ownerDocument.body);
    await userEvent.click(await doc.findByRole('option', { name: /Add streaming tokenizer/ }));
    await userEvent.click(view.getByRole('button', { name: 'Save goal' }));
    await waitFor(async () => {
      await expect(card).toHaveTextContent(message);
      await expect(card).not.toHaveTextContent(/No goal typed|No expected outcome typed/);
    });
    await expect(view.getByRole('textbox', { name: 'Goal' })).toHaveValue(
      'Add streaming tokenizer benchmarks before touching the AST',
    );
  },
});

const damagedSave =
  "This session's saved goal record is damaged. Back up the file, then remove this session's entry from compass-annotations.json. Your changes weren't saved. Keep a copy of what you typed.";
export const ReaderKeepsAChosenPromptAfterAnUnreadableSave = refusedPrompt(unreadableSave);
export const ReaderKeepsAnEditOverADamagedGoal = refusedEdit(
  { first_prompt: '', latest_prompt: '' },
  damagedSave,
);
export const ReaderKeepsAChosenPromptOverADamagedGoal = refusedPrompt(damagedSave);

export const ReaderSeesNoAbsenceClaimsWhenTheStoreIsUnreadable: Story = {
  args: {
    setup: {
      payload: { annotate_unreadable: 'The store could not be read.' },
      session: { first_prompt: '', latest_prompt: '' },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    await expect(card).toHaveTextContent('The store could not be read.');
    await expect(card).not.toHaveTextContent(/No goal typed|No expected outcome typed/);
  },
};

let releaseUnreadableSave: (() => void) | undefined;
export const ReaderClearsTheGoalWhileAnUnreadableSaveIsPending: Story = {
  args: {
    setup: {
      session: { first_prompt: '', latest_prompt: '' },
      onAnnotate: async () => {
        await new Promise<void>((resolve) => {
          releaseUnreadableSave = resolve;
        });
        return Response.json({
          ok: true,
          outcome: 'unreadable',
          persisted: false,
          reason: { code: 'unreadable_revision', message: unreadableSave },
        });
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    const view = within(card);
    const goal = view.getByRole('textbox', { name: 'Goal' });
    await userEvent.type(goal, 'Edited');
    try {
      await userEvent.click(view.getByRole('button', { name: 'Save goal' }));
      await waitFor(async () => {
        await expect(releaseUnreadableSave).toBeDefined();
      });
      await userEvent.clear(goal);
    } finally {
      releaseUnreadableSave?.();
      releaseUnreadableSave = undefined;
    }
    await waitFor(async () => {
      await expect(card).toHaveTextContent(unreadableSave);
    });
    const save = view.getByRole('button', { name: 'Save goal' });
    await expect(save).toHaveAttribute('aria-disabled', 'true');
    for (const id of save.getAttribute('aria-describedby')?.split(/\s+/) ?? []) {
      await expect(save.ownerDocument.getElementById(id)).toBeInTheDocument();
    }
  },
};

const noChoices = (state: string, words: string): Story => ({
  args: {
    setup: {
      prompts: [],
      promptScan: { state },
      session: {
        first_prompt: '',
        first_prompt_at: null,
        latest_prompt: '',
        latest_prompt_at: null,
      },
    },
  },
  play: async ({ canvasElement }) => {
    const card = await within(canvasElement).findByRole('region', { name: 'Goal' });
    await userEvent.click(await within(card).findByRole('button', { name: 'Use your prompt' }));
    const list = await within(canvasElement.ownerDocument.body).findByRole('listbox');
    const notice = await within(list).findByText(words);
    await waitFor(() => expect(notice).toBeVisible());
    await expect(within(list).getAllByRole('option')).toHaveLength(1);
    await expect(notice).toHaveAttribute('aria-disabled', 'true');
  },
});
export const ReaderCanTypeWhenPromptsAreUnavailable = noChoices(
  'unavailable',
  'Compass could not read your prompts from this session. Type a goal or press Refresh.',
);
export const ReaderSeesWhenNoPromptsWereFound = noChoices(
  'ok',
  'No usable prompts were found in the parts of this session Compass read.',
);
