import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { mountShell } from '../shell/testing';
import { recordReceipt } from './model';

const retryUndo = 'The board declined Undo. You can try Undo again now.';
const refreshBoard = 'The board may be out of date. To update it, press Refresh.';
const declined = 'The board declined the save. You can try again.';
const waiting = {
  harness: 'claude',
  project: 'api',
  sid: 'gate',
  title: 'Check deployment',
  state: 'needs_input',
  state_detail: 'Waiting for approval',
};
const flagged = {
  ...waiting,
  sid: 'dirty',
  title: 'Finish the migration',
  state: 'idle',
  ended_at: 900,
  dirty: true,
  changed: 2,
};
const clean = { ...flagged, sid: 'clean', title: 'Update the guide', dirty: false };
const board = { generated: 1000, dismiss: true, sessions: [flagged, clean, waiting] };

it('draws the Waiting on you queue first and counts a gate with a question once', async () => {
  const page = mountShell({
    hash: '#n=attention',
    data: {
      ...board,
      ask: true,
      asks: [{ id: 'ask', harness: 'claude', session_id: 'gate', question: 'Deploy?' }],
    },
  });
  expect(screen.getByRole('link', { name: 'Needs you' })).toBeVisible();
  await page.settle();
  expect(screen.getAllByRole('heading', { level: 2 })[0]?.textContent).toBe('Waiting on you (1)');
  expect(screen.getByRole('link', { name: 'Needs you 2' })).toBeVisible();
  expect(screen.getByText('Deploy?')).toBeVisible();
  expect(screen.getByText('Waiting for approval')).toBeVisible();
});

it('dismisses, undoes and marks read through the server and waits for the board to remove rows', async () => {
  const page = mountShell({ hash: '#n=attention', data: board });
  const post = vi.spyOn(page.shell.runtime.client, 'postDismiss').mockResolvedValue({
    kind: 'ok',
    body: { ok: true, persisted: true },
    status: 200,
    revision: '',
  });
  await page.settle();

  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
  expect(post).toHaveBeenNthCalledWith(1, { harness: 'claude', sid: 'dirty' });
  expect(screen.getByText('Finish the migration')).toBeVisible();
  fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
  expect(post).toHaveBeenNthCalledWith(2, { harness: 'claude', sid: 'dirty', clear: false });

  expect((await screen.findAllByText('Restored.'))[0]).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Mark as read' }));
  expect(post).toHaveBeenNthCalledWith(3, { harness: 'claude', sid: 'clean' });
  expect(screen.getByText('Update the guide')).toBeVisible();
  expect((await screen.findAllByText('Marked as read.'))[0]).toBeVisible();

  page.backend.data = { ...board, sessions: [waiting] };
  await act(async () => void (await page.shell.runtime.refresh()));
  expect(screen.queryByText('Finish the migration')).toBeNull();
  expect(screen.queryByRole('heading', { name: 'Update the guide' })).toBeNull();
  expect(post).toHaveBeenCalledTimes(3);
});

it('shows when another dismissal is saving and allows a new action after it finishes', async () => {
  const page = mountShell({ hash: '#n=attention', data: board });
  await page.settle();
  const post = vi.spyOn(page.shell.runtime.client, 'postDismiss');
  const receipt = {
    kind: 'ok',
    body: { ok: true, persisted: true },
    status: 200,
    revision: '',
  } as const;
  let release: () => void = () => undefined;
  post.mockImplementationOnce(async () => {
    await new Promise<void>((resolve) => {
      release = resolve;
    });
    return receipt;
  });
  post.mockResolvedValueOnce(receipt);

  const read = screen.getByRole<HTMLButtonElement>('button', { name: 'Mark as read' });
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
  expect(read.disabled).toBe(true);
  fireEvent.click(read);
  expect(post).toHaveBeenCalledTimes(1);
  await act(async () => release());
  await waitFor(() => expect(read.disabled).toBe(false));
  fireEvent.click(read);
  expect(post).toHaveBeenNthCalledWith(2, { harness: 'claude', sid: 'clean' });
  await page.settle();
});

it('keeps one waiting row and shows its measured dirty end', async () => {
  const page = mountShell({
    hash: '#n=attention',
    data: {
      ...board,
      sessions: [flagged],
      ask: true,
      asks: [
        { id: 'ask', harness: 'claude', session_id: flagged.sid, question: 'Review the report?' },
      ],
    },
  });
  await page.settle();
  expect(screen.getByRole('heading', { name: 'Waiting on you (1)' })).toBeVisible();
  expect(screen.getByText('Review the report?')).toBeVisible();
  expect(screen.getByText('Session ended with uncommitted work: 2 changed entries')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Needs you 1' })).toBeVisible();
});

it('lets the reader undo a dismissal after another row rejects Mark as read', async () => {
  const page = mountShell({ hash: '#n=attention', data: board });
  await page.settle();
  const reply = (persisted: boolean) => ({
    kind: 'ok' as const,
    body: { ok: true, persisted },
    status: 200,
    revision: '',
  });
  const post = vi
    .spyOn(page.shell.runtime.client, 'postDismiss')
    .mockResolvedValueOnce(reply(true))
    .mockResolvedValueOnce(reply(false))
    .mockResolvedValue(reply(true));
  page.backend.failing = true;
  const dismiss = screen.getByRole('button', { name: 'Dismiss' });
  fireEvent.click(dismiss);
  const read = screen.getByRole('button', { name: 'Mark as read' });
  await waitFor(() => expect((read as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(read);
  await screen.findAllByText(declined);
  expect((dismiss as HTMLButtonElement).disabled).toBe(true);
  const undo = screen.getByRole('button', { name: 'Undo' });
  expect(undo.closest('[data-next-dismiss-receipt]')?.textContent).toContain(
    'Finish the migration',
  );
  fireEvent.click(undo);
  expect(post).toHaveBeenNthCalledWith(3, { harness: 'claude', sid: 'dirty', clear: false });
  await screen.findAllByText('Restored.');
});

it('keeps the reader’s warnings until an accepted board and never revives them', async () => {
  const page = mountShell({ hash: '#n=attention', data: board });
  await page.settle();
  vi.spyOn(page.shell.runtime.client, 'postDismiss').mockResolvedValue({
    kind: 'ok',
    body: { ok: true, persisted: true },
    status: 200,
    revision: '',
  });
  page.backend.failing = true;
  for (const name of ['Dismiss', 'Mark as read']) {
    fireEvent.click(screen.getByRole('button', { name }));
    await waitFor(() => expect(page.shell.runtime.store.getSnapshot().pending).toHaveLength(0));
  }
  const refresh = () => act(async () => void (await page.shell.runtime.refresh()));
  await refresh();
  expect(screen.getAllByRole('button', { name: 'Undo' })).toHaveLength(2);
  expect(document.querySelectorAll('[data-next-dismiss-receipt]')).toHaveLength(2);
  expect(screen.getAllByText(/press Refresh/).length).toBeGreaterThanOrEqual(2);
  page.backend.failing = false;
  page.backend.data = { ...board, sessions: [waiting] };
  await refresh();
  expect(screen.queryByText(/press Refresh/)).toBeNull();
  expect(screen.getAllByRole('button', { name: 'Undo' })).toHaveLength(1);
  page.backend.failing = true;
  await refresh();
  expect(screen.queryByText(/press Refresh/)).toBeNull();
});

const reply = (persisted: boolean) => ({
  kind: 'ok' as const,
  body: { ok: true, persisted },
  status: 200,
  revision: '',
});

it('keeps the saved Undo and lets the reader retry the rejected row after recovery', async () => {
  const page = mountShell({ hash: '#n=attention', data: board });
  await page.settle();
  vi.spyOn(page.shell.runtime.client, 'postDismiss')
    .mockResolvedValueOnce(reply(true))
    .mockResolvedValueOnce(reply(false));
  page.backend.failing = true;
  for (const name of ['Dismiss', 'Mark as read']) {
    fireEvent.click(screen.getByRole('button', { name }));
    await waitFor(() => expect(page.shell.runtime.store.getSnapshot().pending).toHaveLength(0));
  }
  page.backend.failing = false;
  page.backend.data = { ...board, sessions: [clean, waiting] };
  await act(async () => void (await page.shell.runtime.refresh()));
  expect(screen.getByRole('button', { name: 'Undo' })).toHaveAccessibleDescription(
    /Finish the migration/,
  );
  const retry = screen.getByRole('button', { name: 'Mark as read' });
  expect((retry as HTMLButtonElement).disabled).toBe(false);
  expect(retry.closest('article')?.textContent).toContain(declined);
});

it('warns the reader when a pre-save snapshot arrives during Saving and the next refresh fails', async () => {
  let release: () => void = () => undefined;
  let gets = 0;
  const page = mountShell({
    hash: '#n=attention',
    data: board,
    getResponses: {
      '/api/data?usage=1': () => {
        const before = Response.json(
          gets === 0 ? board : { ...board, sessions: [{ ...flagged, last_activity: 950 }] },
          { headers: { 'X-Compass-Revision': '7.1' } },
        );
        if (++gets === 1) return Promise.resolve(before);
        if (gets === 2)
          return new Promise<Response>((resolve) => {
            release = () => resolve(before);
          });
        return Promise.resolve(new Response('', { status: 503 }));
      },
    },
  });
  await page.settle();
  const post = vi.spyOn(page.shell.runtime.client, 'postDismiss').mockResolvedValue(reply(true));
  const earlier = page.shell.runtime.refresh();
  expect(gets).toBe(2);
  const dismiss = screen.getByRole('button', { name: 'Dismiss' });
  fireEvent.click(dismiss);
  await page.settle();
  expect(post).toHaveBeenCalledTimes(1);
  await act(async () => {
    release();
    await earlier;
  });
  await waitFor(() => expect(page.shell.runtime.store.getSnapshot().pending).toHaveLength(0));
  expect(page.shell.runtime.store.getSnapshot().failures).toBe(1);
  expect(screen.getByRole('button', { name: 'Undo' })).toBeVisible();
  expect(document.querySelector('[data-next-dismiss-receipt]')?.textContent).toContain(
    'press Refresh',
  );
  expect((dismiss as HTMLButtonElement).disabled).toBe(true);
});

it.each([true, false])(
  'offers retry only while Undo is available (board disables before reply=%s)',
  async (beforeReply) => {
    const page = mountShell({ hash: '#n=attention', data: board });
    await page.settle();
    let refuse: () => void = () => undefined;
    vi.spyOn(page.shell.runtime.client, 'postDismiss')
      .mockResolvedValueOnce(reply(true))
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            refuse = () => resolve({ kind: 'http-error', status: 503, body: null });
          }),
      );
    const settled = () =>
      waitFor(() => expect(page.shell.runtime.store.getSnapshot().pending).toHaveLength(0));
    const refresh = async (dismiss: boolean) => {
      page.backend.data = { ...board, dismiss };
      await act(async () => void (await page.shell.runtime.refresh()));
    };
    const receipt = () => document.querySelector('[data-next-dismiss-receipt]');
    page.backend.data = { ...board, sessions: [] };
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
    await settled();
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    if (beforeReply) await refresh(false);
    refuse();
    await settled();
    if (!beforeReply) {
      expect(receipt()?.textContent).toContain(retryUndo);
      await refresh(false);
    }
    await page.go('#n=sessions');
    await page.go('#n=attention');
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
    expect(receipt()?.textContent).toContain('Dismissals are unavailable.');
    expect(receipt()?.textContent).not.toMatch(/try .*again/i);
    expect(document.getElementById('next-cockpit-cue-status')?.textContent).toBe(
      'The board declined Undo.',
    );
    await refresh(true);
    expect(receipt()?.textContent).toContain(retryUndo);
    expect(screen.getByRole('button', { name: 'Undo' }).getAttribute('aria-disabled')).not.toBe(
      'true',
    );
  },
);

it('lets the reader retry the right Undo when two projects have the same title', async () => {
  const page = mountShell({
    hash: '#n=attention',
    data: { ...board, sessions: [flagged, { ...flagged, project: 'web', sid: 'second' }] },
  });
  await page.settle();
  const post = vi.spyOn(page.shell.runtime.client, 'postDismiss').mockResolvedValue(reply(true));
  page.backend.failing = true;
  const click = async (button: HTMLElement | undefined) => {
    if (!button) throw new Error('Missing session action');
    fireEvent.click(button);
    await waitFor(() => expect(page.shell.runtime.store.getSnapshot().pending).toHaveLength(0));
  };
  await click(screen.getAllByRole('button', { name: 'Dismiss' })[0]);
  post.mockResolvedValueOnce(reply(false));
  await click(screen.getByRole('button', { name: 'Undo' }));
  const undoReceipt = screen
    .getByRole('button', { name: 'Undo' })
    .closest('[data-next-dismiss-receipt]');
  expect(undoReceipt?.textContent).toContain(retryUndo + ' ' + refreshBoard);
  expect(screen.getByRole('button', { name: 'Undo' }).getAttribute('aria-disabled')).not.toBe(
    'true',
  );
  const saving = click(screen.getAllByRole('button', { name: 'Dismiss' })[1]);
  expect(undoReceipt?.textContent).not.toContain('try Undo again now');
  await saving;
  expect(undoReceipt?.textContent).toContain(retryUndo);
  expect(screen.getAllByRole('button', { name: 'Undo' })).toHaveLength(2);
  const undo = (project: string) =>
    screen.getByRole('button', { name: 'Undo', description: 'Finish the migration · ' + project });
  expect(undo('web')).toBeVisible();
  await click(undo('api'));
  expect(undoReceipt?.textContent).not.toContain('try Undo again now');
  expect(post).toHaveBeenNthCalledWith(4, { harness: 'claude', sid: 'dirty', clear: false });
});

it('drops stored receipts from older boards when the reader saves again', () => {
  const receipt = {
    identity: { harness: 'claude', sid: 'dirty' },
    titleText: 'First',
    lastActivityAt: null,
    text: 'Dismissed.',
    canUndo: true,
    rowError: false,
    warning: false,
    at: 1,
  };
  const previous = new Map([['first', receipt]]);
  const next = recordReceipt(previous, 'second', {
    ...receipt,
    identity: { harness: 'claude', sid: 'clean' },
    at: 2,
  });
  expect([...next.keys()]).toEqual(['second']);
});

const uncertain = 'Compass could not confirm that change. Press Refresh before trying again.';

it('lets the reader retry Dismiss only after a board accepted after the lost reply', async () => {
  const page = mountShell({ hash: '#n=attention', data: board });
  await page.settle();
  let release: () => void = () => undefined;
  const post = vi
    .spyOn(page.shell.runtime.client, 'postDismiss')
    .mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          release = () => resolve({ kind: 'network-error' });
        }),
    )
    .mockResolvedValue(reply(true));
  const dismiss = () => screen.getByRole<HTMLButtonElement>('button', { name: 'Dismiss' });
  const refresh = () => act(async () => void (await page.shell.runtime.refresh()));
  fireEvent.click(dismiss());
  await refresh();
  release();
  await waitFor(() => expect(page.shell.runtime.store.getSnapshot().pending).toHaveLength(0));
  await page.go('#n=sessions');
  await page.go('#n=attention');
  expect(dismiss().disabled).toBe(true);
  fireEvent.click(dismiss());
  expect(post).toHaveBeenCalledTimes(1);
  expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Mark as read' }).disabled).toBe(
    false,
  );
  page.backend.failing = true;
  await refresh();
  expect(dismiss().disabled).toBe(true);
  expect(dismiss().closest('article')?.textContent).toContain(uncertain);
  page.backend.failing = false;
  await refresh();
  expect(screen.queryByText(uncertain)).toBeNull();
  expect(dismiss().disabled).toBe(false);
  fireEvent.click(dismiss());
  expect(post).toHaveBeenCalledTimes(2);
  await screen.findByRole('button', { name: 'Undo' });
});

it('keeps a newer announcement when the reader refreshes after losing a Mark as read reply', async () => {
  const page = mountShell({ hash: '#n=attention', data: board });
  await page.settle();
  vi.spyOn(page.shell.runtime.client, 'postDismiss').mockResolvedValue({ kind: 'network-error' });
  const read = screen.getByRole<HTMLButtonElement>('button', { name: 'Mark as read' });
  fireEvent.click(read);
  await waitFor(() => expect(page.shell.runtime.store.getSnapshot().pending).toHaveLength(0));
  expect(read.disabled).toBe(true);
  act(() => page.shell.runtime.store.acceptData(board, 'later'));
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
  await waitFor(() => expect(page.shell.runtime.store.getSnapshot().pending).toHaveLength(0));
  expect(read.disabled).toBe(true);
  page.shell.announcer.announce('save:goal', 'Goal saved.');
  await act(async () => void (await page.shell.runtime.refresh()));
  expect(screen.queryByText(uncertain)).toBeNull();
  expect(screen.queryByText('Goal saved.')).not.toBeNull();
  expect(read.disabled).toBe(false);
  fireEvent.click(read);
  await waitFor(() => expect(page.shell.runtime.store.getSnapshot().pending).toHaveLength(0));
  expect(document.getElementById('next-cockpit-cue-status')?.textContent).toBe(uncertain);
});

it('keeps Dismiss disabled until the poll accepted during the spinner is displayed', async () => {
  const page = mountShell({ hash: '#n=attention', data: board });
  await page.settle();
  vi.spyOn(page.shell.runtime.client, 'postDismiss').mockResolvedValue({ kind: 'network-error' });
  const dismiss = () => screen.getByRole<HTMLButtonElement>('button', { name: 'Dismiss' });
  const cue = document.getElementById('next-cockpit-cue-status');
  fireEvent.click(dismiss());
  await page.settle();
  act(() => page.shell.runtime.store.acceptData(board, 'held'));
  await waitFor(() => expect(page.shell.runtime.store.getSnapshot().pending).toHaveLength(0));
  expect(dismiss().disabled).toBe(true);
  expect(dismiss().closest('article')?.textContent).toContain(uncertain);
  expect(cue?.textContent).toBe(uncertain);

  await act(async () => void (await page.shell.display.paint({ manual: false, accepted: true })));
  expect(dismiss().disabled).toBe(false);
  expect(dismiss().closest('article')?.textContent).not.toContain(uncertain);
  expect(cue?.textContent).toBe('');
});

it('spares the reader a retry warning when the board refreshed during the spinner', async () => {
  const page = mountShell({ hash: '#n=attention', data: board });
  await page.settle();
  vi.spyOn(page.shell.runtime.client, 'postDismiss').mockResolvedValue({ kind: 'network-error' });
  const dismiss = screen.getByRole<HTMLButtonElement>('button', { name: 'Dismiss' });
  fireEvent.click(dismiss);
  await act(async () => void (await page.shell.runtime.refresh()));
  page.shell.announcer.announce('save:goal', 'Goal saved.');
  await waitFor(() => expect(page.shell.runtime.store.getSnapshot().pending).toHaveLength(0));
  expect(screen.queryByText(uncertain)).toBeNull();
  expect(screen.queryByText('Goal saved.')).not.toBeNull();
  expect(dismiss.disabled).toBe(false);
});

it.each([
  { kind: 'network-error' },
  { kind: 'malformed', status: 200 },
  { kind: 'ok', status: 200, revision: '', body: { persisted: true } },
  { kind: 'ok', status: 200, revision: '', body: { ok: true } },
] as const)('asks the reader to refresh after an unconfirmed save ($kind)', async (result) => {
  const page = mountShell({ hash: '#n=attention', data: board });
  await page.settle();
  vi.spyOn(page.shell.runtime.client, 'postDismiss').mockResolvedValue(result);
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
  await waitFor(() => expect(page.shell.runtime.store.getSnapshot().pending).toHaveLength(0));
  expect(screen.getByRole('button', { name: 'Dismiss' }).closest('article')?.textContent).toContain(
    uncertain,
  );
  expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
  page.backend.data = { ...board, sessions: [clean] };
  await act(async () => void (await page.shell.runtime.refresh()));
  expect(document.querySelector('[data-next-dismiss-receipt]')).toBeNull();
  expect(screen.queryByText(declined)).toBeNull();
});

it('keeps the reader’s saved Undo across a refresh when its reply was lost', async () => {
  const page = mountShell({ hash: '#n=attention', data: board });
  await page.settle();
  vi.spyOn(page.shell.runtime.client, 'postDismiss')
    .mockResolvedValueOnce(reply(true))
    .mockResolvedValueOnce({ kind: 'network-error' });
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
  await waitFor(() => expect(page.shell.runtime.store.getSnapshot().pending).toHaveLength(0));
  await act(async () => void (await page.shell.runtime.refresh()));
  expect(screen.getByRole('button', { name: 'Undo' })).toBeVisible();
});

it('keeps the reader’s Undo after a successful refresh and a different rejected mark', async () => {
  const page = mountShell({ hash: '#n=attention', data: board });
  await page.settle();
  const post = vi
    .spyOn(page.shell.runtime.client, 'postDismiss')
    .mockResolvedValueOnce(reply(true))
    .mockResolvedValueOnce(reply(false))
    .mockResolvedValueOnce(reply(false))
    .mockResolvedValue(reply(true));
  page.backend.data = { ...board, sessions: [clean] };
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
  await waitFor(() => expect(page.shell.runtime.store.getSnapshot().pending).toHaveLength(0));
  expect(screen.queryByRole('button', { name: 'Dismiss' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Mark as read' }));
  await screen.findAllByText(declined);
  fireEvent.click(screen.getByRole('button', { name: 'Mark as read' }));
  await waitFor(() => expect(page.shell.runtime.store.getSnapshot().pending).toHaveLength(0));
  expect(post).toHaveBeenCalledTimes(3);
  fireEvent.click(
    screen.getByRole('button', { name: 'Undo', description: /Finish the migration/ }),
  );
  expect(post).toHaveBeenLastCalledWith({ harness: 'claude', sid: 'dirty', clear: false });
  await screen.findAllByText('Restored.');
  page.backend.data = { ...board, sessions: [{ ...flagged, last_activity: 1100 }] };
  await act(async () => void (await page.shell.runtime.refresh()));
  expect(document.querySelector('[data-next-dismiss-receipt]')?.textContent).toContain('Restored.');
});

it('shows the reader a late dismissal and its warning on returning to Needs you', async () => {
  const page = mountShell({ hash: '#n=attention', data: board });
  await page.settle();
  let release: () => void = () => undefined;
  vi.spyOn(page.shell.runtime.client, 'postDismiss').mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        release = () => resolve(reply(true));
      }),
  );
  page.backend.failing = true;
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
  await page.go('#n=sessions');
  expect(screen.queryByRole('button', { name: 'Dismiss' })).toBeNull();
  release();
  await waitFor(() => expect(page.shell.runtime.store.getSnapshot().pending).toHaveLength(0));
  await page.go('#n=attention');
  const undo = screen.getByRole('button', { name: 'Undo' });
  expect(undo.closest('[data-next-dismiss-receipt]')?.textContent).toContain('press Refresh');
  page.backend.failing = false;
  await act(async () => void (await page.shell.runtime.refresh()));
  expect(undo.closest('[data-next-dismiss-receipt]')?.textContent).not.toContain('press Refresh');
});

it.each([
  { name: 'Dismiss', result: { kind: 'http-error', status: 503, body: null } },
  { name: 'Dismiss', result: { kind: 'ok', status: 200, revision: '', body: { ok: false } } },
  { name: 'Mark as read', result: reply(false) },
] as const)(
  'tells the reader they can retry $name when the board declines the save ($result.kind)',
  async ({ name, result }) => {
    const page = mountShell({ hash: '#n=attention', data: board });
    await page.settle();
    vi.spyOn(page.shell.runtime.client, 'postDismiss').mockResolvedValue(result);
    const button = screen.getByRole<HTMLButtonElement>('button', { name });
    fireEvent.click(button);
    await waitFor(() => expect(button.closest('article')?.textContent).toContain(declined));
    expect(button.disabled).toBe(false);
    expect(document.querySelector('[data-next-dismiss-receipt] p')?.textContent).toBe(declined);
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
  },
);

it('retires Undo when the dismissed session resumes while the reader is away', async () => {
  const row = { ...flagged, last_activity: 901 };
  const page = mountShell({ hash: '#n=attention', data: { ...board, sessions: [row] } });
  await page.settle();
  const post = vi.spyOn(page.shell.runtime.client, 'postDismiss').mockResolvedValue(reply(true));
  page.backend.data = { ...board, sessions: [clean] };
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
  await waitFor(() => expect(page.shell.runtime.store.getSnapshot().pending).toHaveLength(0));
  const refresh = async (sessions: object[]) => {
    page.backend.data = { ...board, generated: 1200, sessions };
    await act(async () => void (await page.shell.runtime.refresh()));
  };
  const resumed = { ...row, last_activity: 1100, ended_at: 1150, title: 'New activity' };
  await refresh([{ ...resumed, last_activity: '1100' }]);
  await refresh([row, { ...resumed, harness: 'codex' }, { ...resumed, sid: 'other' }]);
  expect(screen.getByRole('button', { name: 'Undo' })).toBeVisible();
  await page.go('#n=sessions');
  await refresh([resumed]);
  await page.go('#n=attention');
  expect(screen.getByRole('heading', { name: 'New activity' })).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
  await refresh([clean]);
  expect(document.querySelector('[data-next-dismiss-receipt]')).toBeNull();
  expect(post).toHaveBeenCalledTimes(1);
});

it.each([true, false])(
  'retires Undo before a late reply and reports a confirmed restore (saved=%s)',
  async (saved) => {
    const page = mountShell({ hash: '#n=attention', data: board });
    await page.settle();
    let release: () => void = () => undefined;
    vi.spyOn(page.shell.runtime.client, 'postDismiss')
      .mockResolvedValueOnce(reply(true))
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            release = () => resolve(reply(saved));
          }),
      );
    page.backend.data = { ...board, sessions: [clean] };
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
    await waitFor(() => expect(page.shell.runtime.store.getSnapshot().pending).toHaveLength(0));
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    page.backend.data = {
      ...board,
      generated: 1200,
      sessions: [{ ...flagged, last_activity: 1100 }],
    };
    await act(async () => void (await page.shell.runtime.refresh()));
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
    release();
    await waitFor(() => expect(page.shell.runtime.store.getSnapshot().pending).toHaveLength(0));
    expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
    expect(
      document.querySelector('[data-next-dismiss-receipt]')?.textContent?.includes('Restored.') ??
        false,
    ).toBe(saved);
  },
);
