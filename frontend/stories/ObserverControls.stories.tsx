import type { Meta, StoryObj } from '@storybook/react-vite';
import { expect, userEvent, within } from 'storybook/test';
import { useEffect, useState } from 'react';
import { ObserverControls } from '../src/capacity/ObserverControls';
import { createShell } from '../src/shell/createShell';
import { ShellContext } from '../src/shell/context';
import { createFakeClock, createFakeEnvironment } from '../src/transport/testing';
import { fakeBackend } from '../test/storage_backends';

const focus = { harness: 'claude', sid: 's1' };
const disclosure =
  'A focused refresh sends redacted transcript excerpts and workflow stage through Codex to OpenAI for a goal summary. Each prompt is capped at 16 KB, with a 60-second timeout and one call in flight per session. A focused refresh can include up to three active child sessions. Pause all AI use or --no-observer-model stops these calls.';
const requests: string[] = [];
let finishSummary: () => void;
function GoalExample({
  declined = false,
  outcome,
  failure,
}: {
  readonly declined?: boolean;
  readonly failure?: { status: number; body: unknown };
  readonly outcome?: 'stopped' | 'unconfirmed' | 'pending';
}) {
  const [shell] = useState(() => {
    requests.length = 0;
    let summaries = 0;
    let off = false;
    const reading = () => ({
      ...(off && outcome === 'pending' ? { pause_pending: 'summary' } : {}),
      consent: !off,
      off,
      reason: off ? 'model-calls-paused' : '',
    });
    let generated = 1;
    // One backend for the story: the provider is consulted on every access.
    const backend = fakeBackend(
      declined ? { 'compass.observer-model-consent.v1': 'declined' } : {},
    );
    const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200 });
    return createShell({
      env: createFakeEnvironment({ clock: createFakeClock() }),
      provider: () => backend,
      events: { addEventListener: () => undefined, removeEventListener: () => undefined },
      search: '',
      doc: null,
      reducedMotion: () => true,
      fetch: async (url, init) => {
        if (url.startsWith('/api/data'))
          return json({
            generated: generated++,
            sessions: [],
            reading: reading(),
          });
        if (url === '/api/reading') {
          requests.push(String(init?.body));
          off = JSON.parse(String(init?.body)).consent === 'off';
          return json({ ok: true, reading: reading() });
        }
        const requested = url.includes('observer_model=1');
        if (requested) {
          summaries++;
          requests.push(url);
          if (failure)
            return new Response(JSON.stringify(failure.body), { status: failure.status });
          if (outcome === 'unconfirmed' || (outcome === 'stopped' && summaries === 2)) {
            off = true;
            const reason = outcome === 'unconfirmed' ? 'unstopped-after-pause' : 'stopped-by-pause';
            return new Response(JSON.stringify({ ok: false, produced: false, reason }), {
              status: 409,
            });
          }
          if (outcome === 'stopped' && summaries === 3)
            await new Promise<void>((done) => {
              finishSummary = done;
            });
        }
        return json({
          observer_model: {
            enabled: true,
            disclosure,
            ...(requested && summaries === 1
              ? {
                  notice: {
                    kind: 'goal',
                    provider: 'codex',
                    destination: 'goal.example',
                    tool_output: '',
                    content: 4,
                    at: 1000,
                  },
                }
              : {}),
          },
        });
      },
    });
  });
  useEffect(() => {
    const release = shell.runtime.acquire();
    void shell.runtime
      .refresh()
      .then(() => shell.runtime.loadContext({ projectKey: 'demo', focus }));
    return () => {
      release();
      shell.runtime.dispose();
      shell.display.dispose();
    };
  }, [shell]);
  return (
    <ShellContext.Provider value={shell}>
      <ObserverControls projectKey="demo" focus={focus} />
      <button
        type="button"
        onClick={() =>
          void shell.runtime
            .refresh()
            .then(() => shell.runtime.loadContext({ projectKey: 'demo', focus }))
        }
      >
        Simulate board poll
      </button>
    </ShellContext.Provider>
  );
}
const meta = { title: 'Capacity/Goal summary notice', component: GoalExample } satisfies Meta<
  typeof GoalExample
>;
export default meta;
type Story = StoryObj<typeof meta>;
export const DirectRequestAndOnePressOff: Story = {
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    const summarize = await canvas.findByRole('button', { name: 'Summarize this session' });
    await expect(requests).toHaveLength(0);
    await expect(canvas.getByRole('button', { name: 'Pause all AI use' })).toBeVisible();
    await userEvent.click(summarize);
    await expect(await canvas.findByText('Words go to: goal.example')).toBeVisible();
    const notice = canvas.getByRole('region', { name: 'Model request notice' });
    await expect(notice).toBeVisible();
    await expect(notice).toHaveTextContent(
      'Pause stops Compass from sending session text to Claude Code or Codex until you resume. It cannot undo charges for text already sent.',
    );
    await expect(notice).toHaveTextContent('Each prompt is capped at 16 KB');
    await expect(notice).toHaveTextContent(
      'Pause all AI use or --no-observer-model stops these calls.',
    );
    await expect(requests).toHaveLength(1);
    // The next revision's passive read carries no notice; the notice and its one off switch stay.
    await userEvent.click(canvas.getByRole('button', { name: 'Simulate board poll' }));
    await new Promise((done) => setTimeout(done, 50));
    await expect(canvas.getByText('Words go to: goal.example')).toBeVisible();
    await expect(canvas.getAllByRole('button', { name: 'Pause all AI use' })).toHaveLength(1);
    await expect(requests).toHaveLength(1);
    await userEvent.click(canvas.getByRole('button', { name: 'Pause all AI use' }));
    await expect(
      await canvas.findByText('AI use is paused. Nothing is sent until you resume.'),
    ).toBeVisible();
    await expect(canvas.queryByRole('button', { name: 'Summarize this session' })).toBeNull();
    await expect(JSON.parse(requests[1] ?? '{}')).toEqual({
      consent: 'off',
      press: true,
      observer_model: 1,
    });
  },
};

export const ReaderPausesAsASummaryStarts: Story = {
  args: { outcome: 'pending' },
  play: async ({ canvas }) => {
    await userEvent.click(await canvas.findByRole('button', { name: 'Pause all AI use' }));
    await expect(
      await canvas.findByText(/cannot yet confirm that a summary has stopped/),
    ).toBeVisible();
    await expect(canvas.queryByText(/Nothing is sent until/)).toBeNull();
  },
};

export const SummaryDeclineKeptAfterTheUpgrade: Story = {
  args: { declined: true },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await expect(
      await canvas.findByText(
        'Goal summaries are off in this browser. Nothing is sent for a summary until you turn them back on.',
      ),
    ).toBeVisible();
    await expect(canvas.queryByRole('button', { name: 'Summarize this session' })).toBeNull();
    await userEvent.click(canvas.getByRole('button', { name: 'Turn on summaries' }));
    await expect(
      await canvas.findByRole('button', { name: 'Summarize this session' }),
    ).toBeVisible();
    await expect(requests).toHaveLength(0);
  },
};

export const TheReaderCanRetryTheGoalSummaryAfterResuming: Story = {
  args: { outcome: 'stopped' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await userEvent.click(await canvas.findByRole('button', { name: 'Summarize this session' }));
    await expect(await canvas.findByText('Words go to: goal.example')).toBeVisible();
    await userEvent.click(canvas.getByRole('button', { name: 'Summarize this session' }));
    const message =
      'Pausing AI use stopped the goal summary. After you resume AI use, press Summarize this session again.';
    await expect(await canvas.findByText(message)).toBeVisible();
    await expect(canvas.queryByRole('region', { name: 'Model request notice' })).toBeNull();
    await userEvent.click(canvas.getByRole('button', { name: 'Simulate board poll' }));
    const resume = await canvas.findByRole('button', { name: 'Resume AI use' });
    await expect(canvas.getByText(message)).toBeVisible();
    await userEvent.click(resume);
    await expect(requests).toHaveLength(3);
    await userEvent.click(await canvas.findByRole('button', { name: 'Summarize this session' }));
    try {
      await expect(
        await canvas.findByText('The requested model summary is in progress.'),
      ).toBeVisible();
      await expect(canvas.queryByText(message)).toBeNull();
      await expect(requests).toHaveLength(4);
    } finally {
      finishSummary();
    }
    await expect(await canvas.findByText(/The refresh returned/)).toBeVisible();
  },
};

export const TheReaderKnowsTheSummaryMayStillBeRunning: Story = {
  args: { outcome: 'unconfirmed' },
  play: async ({ canvasElement }) => {
    const canvas = within(canvasElement);
    await userEvent.click(await canvas.findByRole('button', { name: 'Summarize this session' }));
    await expect(await canvas.findByText(/goal summary may still be running/)).toBeVisible();
    await expect(
      canvas.queryByText(/stopped the goal summary|press Summarize this session again/),
    ).toBeNull();
    await userEvent.click(canvas.getByRole('button', { name: 'Simulate board poll' }));
    await expect(await canvas.findByRole('button', { name: 'Resume AI use' })).toBeVisible();
    await expect(canvas.getByText(/goal summary may still be running/)).toBeVisible();
  },
};

function summaryFailure(status: number, body: unknown): Story {
  return {
    args: { failure: { status, body } },
    play: async ({ canvasElement }) => {
      const canvas = within(canvasElement);
      await userEvent.click(await canvas.findByRole('button', { name: 'Summarize this session' }));
      await expect(
        await canvas.findByText('The summary request failed. Local analysis remains available.'),
      ).toBeVisible();
    },
  };
}

export const AnUnrelatedSummaryConflict = summaryFailure(409, { reason: 'other' });
export const AnUnrelatedSummaryStatus = summaryFailure(503, { reason: 'stopped-by-pause' });
export const AMalformedSummaryConflict = summaryFailure(409, null);
