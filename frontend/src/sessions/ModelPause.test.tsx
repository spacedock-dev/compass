import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { fact, mountDrift, POLICY } from '../drift/testing';
import { editGoal, goalBox, type } from '../intent/panel.testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  NOTICE,
  SummaryPage,
  defaultAnswer,
  grant,
  job,
  poll,
  script,
  storedSummary,
} from '../../stories/summary.scenario';

beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  Object.defineProperty(Element.prototype, 'scrollIntoView', {
    value: vi.fn(),
    configurable: true,
  });
});

/* Every query that waits runs before its `act`, never inside one: Testing Library turns IS_REACT_ACT_ENVIRONMENT off
   while a `findBy` polls, and a Base UI animation-frame update landing in that window inside an open act scope made
   React warn that the environment does not support act (measured on CI, 2026-10-28). */

/* The copy inside "What is sent", which these tests open: the Drift card head holds another
   (usability review, 2026-10-20). */
const popoverPause = async (): Promise<HTMLElement> =>
  (await screen.findAllByRole('button', { name: 'Pause all AI use' })).find(
    (button) => !button.matches('[data-next-focus^="reading-off-head:"]'),
  ) as HTMLElement;

it('links paused progress and the unsaved direction choice to their own reasons', async () => {
  const page = mountDrift({
    facts: [fact('later', 1005)],
    payload: { reading: { ...POLICY, off: true } },
  });
  await page.settle();
  editGoal();
  type(goalBox(), 'New unsaved words.');
  await page.settle();

  const reasonFor = (label: string) => {
    // Check progress is drawn in the header and in Is it on track?; every copy names the same reason.
    const ids = screen
      .getAllByRole('button', { name: label })
      .map((control) => control.getAttribute('aria-describedby') ?? '');
    expect(new Set(ids).size).toBe(1);
    const id = ids[0] ?? '';
    expect(id).not.toBe('');
    expect(document.querySelectorAll(`[id="${id}"]`)).toHaveLength(1);
    return document.getElementById(id)?.textContent;
  };
  expect(reasonFor('Check progress')).toBe('AI use is paused. Nothing is sent until you resume.');
  expect(reasonFor('Leave it')).toBe('Save your goal or undo your edit to check progress.');
});

describe('the summaries switch is nested under Pause model calls', () => {
  it.each([true, false])('keeps the summaries answer %s through pause and resume', async (off) => {
    render(
      <SummaryPage
        ended={false}
        grant={grant({ off, consent: !off, reason: off ? 'summaries-off' : '' })}
      />,
    );
    const drift = await screen.findByRole('region', { name: 'Is it on track?' });
    await act(async () => {
      fireEvent.click(within(drift).getByRole('button', { name: /What is sent/ }));
    });
    const pause = await popoverPause();
    await act(async () => {
      fireEvent.click(pause);
    });
    const region = await screen.findByRole('region', { name: "What's happened so far" });
    const label = off ? 'Turn summaries on' : 'Turn off summaries';
    await waitFor(() =>
      expect(
        within(region).getByRole('button', { name: label }).getAttribute('aria-disabled'),
      ).toBe('true'),
    );
    expect(within(region).getByText('Model calls are paused')).toBeVisible();
    await act(async () => {
      fireEvent.click(within(region).getByRole('button', { name: label }));
    });
    expect(script.posts).toHaveLength(0);
    const resume = await screen.findByRole('button', { name: 'Resume AI use' });
    await act(async () => {
      fireEvent.click(resume);
    });
    await waitFor(() => expect(script.paused).toBe(false));
    await act(async () => {
      await poll();
    });
    const sent = within(region).queryByRole('button', { name: /What is sent/ });
    if (sent)
      await act(async () => {
        fireEvent.click(sent);
      });
    await waitFor(() =>
      expect(screen.getByRole('button', { name: label }).getAttribute('aria-disabled')).not.toBe(
        'true',
      ),
    );
    expect(script.grant?.['off']).toBe(off);
    expect(script.posts).toHaveLength(0);
    expect(script.masterPosts).toEqual([
      { consent: 'off', press: true, observer_model: 1 },
      { consent: 'on', press: true, observer_model: 1 },
    ]);
  });

  it.each(['model-calls-paused', 'stopped-by-pause'])(
    'allows a fresh summary after a past pause (%s)',
    async (reason) => {
      render(
        <SummaryPage
          ended={false}
          grant={grant()}
          summary={storedSummary({ job: job({ state: 'refused', reason }) })}
        />,
      );
      const region = await screen.findByRole('region', { name: "What's happened so far" });
      await within(region).findByText(/Pausing AI use stopped this summary/);
      expect(region.textContent).not.toMatch(/are paused|until you resume/);
      expect(script.posts).toHaveLength(0);
      expect(region.textContent).not.toContain('This summary does not cover every part');
      const retry = within(region).getByRole('button', { name: 'Summarize again' });
      await act(async () => {
        fireEvent.click(retry);
      });
      await waitFor(() => expect(script.posts).toHaveLength(1));
    },
  );

  it.each([true, false])(
    'keeps a pending stop visible until a later poll confirms it (summaries off %s)',
    async (off) => {
      render(
        <SummaryPage
          ended={false}
          grant={grant({
            consent: false,
            off,
            reason: 'model-calls-paused',
            pause_pending: 'summary',
          })}
          summary={storedSummary()}
        />,
      );
      const region = await screen.findByRole('region', { name: "What's happened so far" });
      await within(region).findByText(/cannot yet confirm that a summary has stopped/);
      await act(async () => {
        await poll();
      });
      expect(region.textContent).toContain('If the warning stays, leave AI use paused.');
      expect(region.textContent).not.toContain('Nothing is sent');
      script.grant = { ...script.grant, pause_pending: undefined };
      await act(async () => {
        await poll();
      });
      await waitFor(() => expect(region.textContent).not.toContain('cannot yet confirm'));
      expect(region.textContent).toContain('Nothing is sent');
    },
  );

  it.each([
    ['complete', 'model-calls-paused'],
    ['refused', 'store-unavailable'],
  ])('does not offer a pause retry for %s / %s', async (state, reason) => {
    render(
      <SummaryPage
        ended={false}
        grant={grant()}
        summary={storedSummary({ job: job({ state, reason }) })}
      />,
    );
    const region = await screen.findByRole('region', { name: "What's happened so far" });
    await within(region).findByRole('button', { name: 'Turn off summaries' });
    expect(within(region).queryByRole('button', { name: 'Summarize again' })).toBeNull();
  });

  it('ignores an old pending signal when the current grant allows work', async () => {
    render(
      <SummaryPage
        grant={grant({ pause_pending: 'summary' })}
        summary={storedSummary({ job: job({ state: 'running' }) })}
      />,
    );
    const region = await screen.findByRole('region', { name: "What's happened so far" });
    await within(region).findByRole('button', { name: 'Cancel' });
    expect(region.textContent).not.toContain('cannot yet confirm');
  });

  it('keeps the incomplete summary explanation if a retry was stopped before its first part', async () => {
    render(
      <SummaryPage
        ended={false}
        grant={grant()}
        summary={storedSummary({
          lede_reason: 'stopped',
          lede: null,
          job: job({ state: 'refused', reason: 'stopped-by-pause' }),
        })}
      />,
    );
    const region = await screen.findByRole('region', { name: "What's happened so far" });
    await within(region).findByText(/Pausing AI use stopped this summary/);
    expect(region.textContent).toContain('This summary does not cover every part');
  });

  it('warns while the paused job is still stopping', async () => {
    render(
      <SummaryPage
        grant={grant({ consent: false, reason: 'model-calls-paused', pause_pending: 'summary' })}
        summary={storedSummary({ job: job({ state: 'stopping' }) })}
      />,
    );
    const region = await screen.findByRole('region', { name: "What's happened so far" });
    await within(region).findByText(/cannot yet confirm that a summary has stopped/);
  });

  it('disables the summary switch when a running summary stops for the master pause', async () => {
    render(<SummaryPage summary={storedSummary({ job: job({ part: 1 }) })} />);
    const drift = await screen.findByRole('region', { name: 'Is it on track?' });
    await act(async () => {
      fireEvent.click(within(drift).getByRole('button', { name: /What is sent/ }));
    });
    const pause = await popoverPause();
    await act(async () => {
      fireEvent.click(pause);
    });
    const region = await screen.findByRole('region', { name: "What's happened so far" });
    await waitFor(() =>
      expect(script.summary?.['job']).toMatchObject({
        state: 'stopping',
        reason: 'model-calls-paused',
      }),
    );
    await waitFor(() =>
      expect(
        within(region)
          .getByRole('button', { name: 'Turn off summaries' })
          .getAttribute('aria-disabled'),
      ).toBe('true'),
    );
    expect(within(region).getByText('Model calls are paused')).toBeVisible();
    expect(script.posts).toHaveLength(0);
  });

  it('drops a held summary notice when model calls are paused', async () => {
    render(
      <SummaryPage
        ended={false}
        summary={storedSummary({
          out_of_date: {
            kind: 'appended',
            reason: null,
            affected_blocks: [],
            new_entries: 2,
            appendable: true,
            action: 'update',
          },
        })}
        answer={(path, body) =>
          path !== '/api/summary' || 'consent' in body
            ? defaultAnswer(path, body)
            : {
                status: 202,
                body: { ok: true, job: job({ state: 'complete', notice: NOTICE }), notice: NOTICE },
              }
        }
      />,
    );
    const region = await screen.findByRole('region', { name: "What's happened so far" });
    const update = await within(region).findByRole('button', { name: 'Update summary' });
    await act(async () => {
      fireEvent.click(update);
    });
    await waitFor(() => expect(region.querySelector('[data-next-summary-notice]')).not.toBeNull());
    /* The summary stands, so the notice is folded to one line and is not a second "Model request notice"
       region beside the drift card's. */
    expect(region.querySelector('[data-next-summary-notice-folded]')).not.toBeNull();
    expect(within(region).queryByRole('region', { name: /request notice/ })).toBeNull();
    const drift = await screen.findByRole('region', { name: 'Is it on track?' });
    await act(async () => {
      fireEvent.click(within(drift).getByRole('button', { name: /What is sent/ }));
    });
    const pause = await popoverPause();
    await act(async () => {
      fireEvent.click(pause);
    });
    await waitFor(() =>
      expect(
        within(region)
          .getByRole('button', { name: 'Turn off summaries' })
          .getAttribute('aria-disabled'),
      ).toBe('true'),
    );
    /* The server cleared every notice with the pause; the tab does not keep drawing one. */
    expect(region.querySelector('[data-next-summary-notice]')).toBeNull();
  });
});
